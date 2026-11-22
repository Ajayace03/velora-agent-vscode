import * as vscode from 'vscode';
import * as crypto from 'crypto';
import * as fs from 'fs';
import * as path from 'path';
import { ensurePythonEnvironment } from './pythonEnv';
import { runProcess } from './process';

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

export type RunOutcome =
    | { status: 'success'; outputPath: string; issues: string[] }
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
    apiKey: string,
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

    const config = vscode.workspace.getConfiguration('ai-project-refactorer');
    const args = [
        path.join(context.extensionPath, 'agent', 'run_agent.py'),
        '--project-path', projectPath,
        '--work-dir', workDir,
        '--output-dir', outputDir,
        '--persona', input.persona,
        '--pain-points', input.painPoints,
        '--use-cases', input.useCases,
        '--success-metrics', input.successMetrics,
    ];
    if (config.get<boolean>('runEntryPoints')) {
        args.push('--run-entry-points');
    }
    const env: NodeJS.ProcessEnv = {
        ...process.env,
        GOOGLE_API_KEY: apiKey,
        PYTHONIOENCODING: 'utf-8',
        PYTHONUNBUFFERED: '1',
    };
    const model = (config.get<string>('model') ?? '').trim();
    if (model) {
        env.VELORA_MODEL = model;
    }

    output.appendLine('---------------------------------------------------');
    let result: { outputPath: string; issues: string[] } | undefined;

    const onLine = (line: string, stream: 'stdout' | 'stderr') => {
        if (stream === 'stdout' && line.startsWith('{')) {
            try {
                const entry = JSON.parse(line);
                if (entry.type === 'progress') {
                    const message = entry.phase ? `Phase ${entry.phase}: ${entry.message}` : String(entry.message);
                    progress.report({ message });
                    output.appendLine(`>>> ${message}`);
                    return;
                }
                if (entry.type === 'result') {
                    result = { outputPath: String(entry.outputPath), issues: Array.isArray(entry.issues) ? entry.issues : [] };
                    return;
                }
            } catch {
                // Not one of our JSON lines; log it as is.
            }
        }
        // stderr carries Python warnings and tracebacks; it is logged, not treated as failure.
        output.appendLine(line);
    };

    let code: number | null;
    try {
        ({ code } = await runProcess(pythonPath, args, { cwd: workDir, env, onLine, token }));
    } catch (error) {
        const message = `Could not start the agent: ${error instanceof Error ? error.message : String(error)}`;
        output.appendLine(`[ERROR] ${message}`);
        return { status: 'error', message };
    }

    output.appendLine('---------------------------------------------------');
    if (token.isCancellationRequested) {
        output.appendLine('>>> The agent was cancelled.');
        return { status: 'cancelled' };
    }
    if (code === 0) {
        output.appendLine('>>> Velora finished successfully!');
        return { status: 'success', outputPath: result?.outputPath ?? outputDir, issues: result?.issues ?? [] };
    }
    output.appendLine(`>>> The agent exited with code ${code}.`);
    const message = (code !== null && EXIT_CODE_MESSAGES[code]) || `The agent stopped with exit code ${code}.`;
    return { status: 'error', message: `${message} See the "Velora AI Agent" output for details.` };
}
