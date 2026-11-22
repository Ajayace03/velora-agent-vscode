import * as vscode from 'vscode';
import * as crypto from 'crypto';
import * as fs from 'fs';
import * as path from 'path';
import { CoreClient, CoreError } from './coreClient';
import { ensurePythonEnvironment } from './pythonEnv';
import { SECTION } from './settings';

export const PERSONAS = ['Developer', 'Data Scientist', 'Researcher', 'Student'] as const;
export const OUTPUT_DIR_NAME = 'structured_project';
export const OUTPUT_MARKER = '.velora-output';
const MAX_FIELD_LENGTH = 2000;

export interface AgentInput {
    persona: typeof PERSONAS[number];
    painPoints: string;
    useCases: string;
    successMetrics: string;
}

export interface TokenUsage {
    inputTokens: number;
    outputTokens: number;
    thinkingTokens: number;
    totalTokens: number;
    calls: number;
}

export interface HealthChange {
    before: number;
    after: number;
    change: number;
}

/** What the core's `run` method returns. */
export interface RunResult {
    outputPath: string;
    issues: string[];
    usage: TokenUsage;
    health: HealthChange | null;
    warnings: string[];
    gitignored: number;
    offline: boolean;
    budget: { limit: number | null; estimated: number; used: number; skipped: string[] };
}

/** True when Velora is set to plan without any AI (no API key needed). */
export function isOffline(): boolean {
    return vscode.workspace.getConfiguration(SECTION).get<string>('provider') === 'offline';
}

export type RunOutcome =
    | { status: 'success'; outputPath: string; issues: string[]; usage?: TokenUsage; health?: HealthChange | null;
        warnings?: string[]; offline?: boolean }
    | { status: 'cancelled' }
    | { status: 'error'; message: string };

/** Validates the form data posted by the webview. Returns the input or an error message. */
export function parseAgentInput(data: unknown): AgentInput | string {
    if (typeof data !== 'object' || data === null) {
        return 'Invalid form data.';
    }
    const record = data as Record<string, unknown>;
    const persona = record.persona;
    if (typeof persona !== 'string' || !(PERSONAS as readonly string[]).includes(persona)) {
        return 'Please choose a valid role.';
    }
    const fields = ['painPoints', 'useCases', 'successMetrics'] as const;
    const values: Partial<Record<typeof fields[number], string>> = {};
    for (const field of fields) {
        const value = record[field];
        if (typeof value !== 'string' || !value.trim()) {
            return 'Please fill in all fields.';
        }
        if (value.length > MAX_FIELD_LENGTH) {
            return `Each answer must be at most ${MAX_FIELD_LENGTH} characters.`;
        }
        values[field] = value.trim();
    }
    return { persona: persona as AgentInput['persona'], ...(values as Record<typeof fields[number], string>) };
}

const EXIT_CODE_MESSAGES: Record<number, string> = {
    1: 'The agent hit an unexpected error.',
    2: 'Phase 1 (Discovery & Strategy) failed. Check that your API key is valid.',
    3: 'Phase 2 (Execution & Refactoring) failed.',
    4: 'Phase 3 (Documentation & Verification) failed.',
};

export async function runAgent(
    context: vscode.ExtensionContext,
    output: vscode.OutputChannel,
    projectPath: string,
    input: AgentInput,
    apiKey: string | undefined,
    progress: vscode.Progress<{ message?: string }>,
    token: vscode.CancellationToken,
): Promise<RunOutcome> {
    output.clear();
    output.show(true);
    output.appendLine('>>> Starting Velora AI Agent...');
    output.appendLine(`>>> Project: ${projectPath}`);

    let pythonPath: string;
    try {
        pythonPath = await ensurePythonEnvironment(context, output, progress, token);
    } catch (error) {
        if (token.isCancellationRequested || error instanceof vscode.CancellationError) {
            return { status: 'cancelled' };
        }
        const message = error instanceof Error ? error.message : String(error);
        output.appendLine(`[SETUP ERROR] ${message}`);
        return { status: 'error', message };
    }

    // Intermediate files go to the extension's storage, not into the user's project.
    const projectId = crypto.createHash('sha1').update(projectPath).digest('hex').slice(0, 12);
    const workDir = path.join(context.globalStorageUri.fsPath, 'runs', projectId);
    fs.mkdirSync(workDir, { recursive: true });
    const outputDir = path.join(projectPath, OUTPUT_DIR_NAME);

    const config = vscode.workspace.getConfiguration(SECTION);
    const model = ((config.get<string>('customModel') ?? '').trim() || (config.get<string>('model') ?? '')).trim();

    output.appendLine('---------------------------------------------------');
    // The key travels in the environment, never in protocol messages or logs.
    const core = new CoreClient({
        pythonPath,
        corePath: path.join(context.extensionPath, 'core'),
        cwd: workDir,
        env: { GOOGLE_API_KEY: apiKey ?? '' },
        onNotification: (method, params) => {
            if (method === 'progress') {
                const message = params.phase ? `Phase ${params.phase}: ${params.message}` : String(params.message);
                progress.report({ message });
                output.appendLine(`>>> ${message}`);
            } else if (method === 'log') {
                output.appendLine(String(params.message ?? ''));
            }
        },
        // Python warnings and tracebacks: logged, not treated as failure by themselves.
        onStderr: line => output.appendLine(line),
    });

    try {
        const info = await core.request<{ version: string; model: string }>('initialize', { model: model || null }, token);
        output.appendLine(`>>> Velora core ${info.version}, model: ${info.model}`);
        const offline = isOffline();
        const result = await core.request<RunResult>('run', {
            projectPath,
            workDir,
            outputDir,
            persona: input.persona,
            painPoints: input.painPoints,
            useCases: input.useCases,
            successMetrics: input.successMetrics,
            runEntryPoints: config.get<boolean>('runEntryPoints') ?? false,
            offline,
            maxTokens: config.get<number>('maxTokensPerRun') ?? 10000,
        }, token);
        await core.request('shutdown', {}, token).catch(() => undefined);
        output.appendLine('---------------------------------------------------');
        const limit = result.budget?.limit ? ` of a ${result.budget.limit}-token budget` : '';
        const usage = offline ? 'offline, no AI used'
            : `AI usage: ${result.usage.totalTokens} tokens in ${result.usage.calls} call(s)${limit}`;
        output.appendLine(`>>> Velora finished successfully! (${usage})`);
        return {
            status: 'success', outputPath: result.outputPath || outputDir, issues: result.issues ?? [],
            usage: result.usage, health: result.health, warnings: result.warnings ?? [], offline: result.offline,
        };
    } catch (error) {
        output.appendLine('---------------------------------------------------');
        if (token.isCancellationRequested || error instanceof vscode.CancellationError) {
            output.appendLine('>>> The agent was cancelled.');
            return { status: 'cancelled' };
        }
        if (error instanceof CoreError) {
            const exitCode = error.data?.exitCode;
            // Phase failures get a friendly summary; anything else keeps the core's own message.
            const known = exitCode !== undefined && exitCode > 1 ? EXIT_CODE_MESSAGES[exitCode] : undefined;
            output.appendLine(`>>> ${error.message}`);
            return { status: 'error', message: `${known ?? error.message} See the "Velora AI Agent" output for details.` };
        }
        const message = error instanceof Error ? error.message : String(error);
        output.appendLine(`[ERROR] ${message}`);
        return { status: 'error', message };
    } finally {
        core.dispose();
    }
}
