import * as vscode from 'vscode';
import * as crypto from 'crypto';
import * as fs from 'fs';
import * as path from 'path';
import { CoreClient, CoreError } from './coreClient';
import { completeWithEditorModel } from './editorModels';
import { ensurePythonEnvironment } from './pythonEnv';
import { SECTION } from './settings';

export const PERSONAS = ['Developer', 'Data Scientist', 'Researcher', 'Student'] as const;
export const OUTPUT_DIR_NAME = 'structured_project';
export const OUTPUT_MARKER = '.velora-output';
const MAX_FIELD_LENGTH = 2000;

export type ApplyMode = 'copy' | 'git';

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

export interface GitInfo {
    isRepo: boolean;
    clean: boolean;
    branch: string | null;
    reason: string | null;
}

/** What the core's `plan` method returns (nothing has been written yet). */
export interface PlanResult {
    planId: string;
    fileMapping: Record<string, string>;
    reasons: Record<string, string>;
    groups: { id: string; label: string; modules: string[] }[];
    warnings: string[];
    notes: string[];
    source: string;
    persona: string;
    healthBefore: { score: number; deductions: { points: number; reason: string }[] } | null;
    gitignored: number;
    projectRoot: string;
    outputRoot: string;
    usage: TokenUsage;
    estimate: { total: number; aiCalls: number };
    git: GitInfo;
}

export interface FileChange {
    from: string;
    to: string;
    rewritten: boolean;
    original: string | null;
    repaired?: boolean;
}

export interface VerifyCheck {
    name: string;
    label: string;
    status: 'passed' | 'warning' | 'failed' | 'skipped';
    detail: string;
    before: number | null;
    after: number | null;
    new: number;
    fixed: number;
}

export interface VerifyProblem {
    check: string;
    code: string;
    path: string;
    line: number;
    message: string;
    symbol: string;
    severity: 'error' | 'warning';
}

export interface VerifyRepair {
    path: string;
    line: number;
    statement: string;
    target: string;
    source: 'local' | 'ai';
    reason: string;
}

/** The result compared with the original project: only new problems count. */
export interface Verification {
    passed: boolean | null;          // null: verification could not run
    error?: string;
    checks?: VerifyCheck[];
    newErrors?: number;
    newWarnings?: number;
    fixed?: number;
    newProblems?: VerifyProblem[];
    repairs?: VerifyRepair[];
    notes?: string[];
}

/** One file from the generate step: created, kept (already there) or skipped. */
export interface GeneratedFile {
    path: string;
    status: 'created' | 'kept' | 'skipped';
    detail: string;
}

/** Which files to generate (`velora.generate`); every kind defaults to on. */
export const GENERATED_KINDS = ['pyproject', 'importContract', 'ci', 'preCommit', 'envExample', 'agentsMd',
    'testSkeleton', 'migration', 'reference', 'packageDocstrings', 'dataDocs', 'projectDocs'] as const;
export type GenerateOptions = Record<typeof GENERATED_KINDS[number], boolean>;

export interface VerifyOptions {
    importSmoke: boolean;
    runTests: boolean;
    typeChecker: 'auto' | 'off';
    python: string | null;
}

/** What the core's `apply` method returns. */
export interface ApplyResult {
    runId: string;
    mode: ApplyMode;
    outputPath: string;
    branch: string | null;
    originalBranch: string | null;
    commit: string | null;
    issues: string[];
    usage: TokenUsage;
    health: HealthChange | null;
    warnings: string[];
    gitignored: number;
    offline: boolean;
    rewrites: { pythonFiles: number; notebooks: number; configFiles: number; dataPaths: number; warnings: string[] };
    dataPaths: string[];
    changes: FileChange[];
    budget: { limit: number | null; estimated: number; used: number; skipped: string[] };
    verification: Verification;
    generated: GeneratedFile[];
}

/** What the core's `updateDocs` method returns: the docs rebuilt from the code, nothing moved. */
export interface DocsUpdateResult {
    runId: string | null;            // null: nothing changed, so there is nothing to undo
    projectPath: string;
    persona: string;
    created: string[];
    updated: string[];
    kept: string[];
    docsCheck: { problems: { path: string; code: string; message: string }[] };
    deep: boolean;
    usage: TokenUsage;
    offline: boolean;
}

/** What the core's `sync` method returns: where new files go and, once applied, the run. */
export interface SyncResult {
    projectPath: string;
    persona: string;
    codeRoot: string;
    placements: Record<string, string>;
    reasons: Record<string, string>;
    left: { path: string; why: string }[];
    note: string;
    applied: boolean;
    runId?: string;
    mode?: 'git' | 'inplace';
    branch?: string | null;
    originalBranch?: string | null;
    commit?: string | null;
    rewritten?: string[];
    verification?: Verification;
}

/** Docs kinds `velora.generate` can turn off for "Update Docs" (the others are not docs). */
const DOCS_KINDS = ['envExample', 'agentsMd', 'reference', 'packageDocstrings', 'dataDocs', 'projectDocs'] as const;

export type Outcome<T> =
    | { status: 'success'; result: T }
    | { status: 'cancelled' }
    | { status: 'error'; message: string };

export type Provider = 'gemini' | 'openaiCompatible' | 'editor' | 'offline';

/** The configured provider (`velora.provider`). */
export function provider(): Provider {
    const value = vscode.workspace.getConfiguration(SECTION).get<string>('provider');
    return value === 'openaiCompatible' || value === 'editor' || value === 'offline' ? value : 'gemini';
}

/** True when Velora is set to plan without any AI (no API key needed). */
export function isOffline(): boolean {
    return provider() === 'offline';
}

/** What `initialize` tells the core about the model, and the environment it needs. */
export function providerSettings(apiKey: string | undefined): { params: Record<string, unknown>; env: Record<string, string> } {
    const config = vscode.workspace.getConfiguration(SECTION);
    const chosen = provider();
    if (chosen === 'openaiCompatible') {
        return {
            params: { provider: 'openaiCompatible', baseUrl: (config.get<string>('openaiCompatible.baseUrl') ?? '').trim(),
                model: (config.get<string>('openaiCompatible.model') ?? '').trim() || null },
            env: { VELORA_OPENAI_API_KEY: apiKey ?? '', GOOGLE_API_KEY: '', VELORA_SECRET_ENV: 'VELORA_OPENAI_API_KEY' },
        };
    }
    if (chosen === 'editor') {
        return { params: { provider: 'editor', model: (config.get<string>('editorModel') ?? '').trim() || null },
            env: { GOOGLE_API_KEY: '' } };
    }
    const model = ((config.get<string>('customModel') ?? '').trim() || (config.get<string>('model') ?? '')).trim();
    return { params: { provider: chosen === 'offline' ? 'offline' : 'gemini', model: model || null },
        env: { GOOGLE_API_KEY: apiKey ?? '', ...(apiKey ? { VELORA_SECRET_ENV: 'GOOGLE_API_KEY' } : {}) } };
}

/** Verification settings (`velora.verify.*`) for the core's `apply` and `verify` methods. */
export function verifyOptions(): VerifyOptions {
    const config = vscode.workspace.getConfiguration(SECTION);
    const python = (config.get<string>('verify.projectPython') ?? '').trim();
    return {
        importSmoke: config.get<boolean>('verify.runImportSmokeTest') ?? false,
        runTests: config.get<boolean>('verify.runTests') ?? false,
        typeChecker: config.get<string>('verify.typeChecker') === 'off' ? 'off' : 'auto',
        python: python || null,
    };
}

/** `velora.generate` as the core's `generate` option: unknown keys dropped, non-booleans ignored. */
export function generateOptions(): GenerateOptions {
    const value = vscode.workspace.getConfiguration(SECTION).get<Record<string, unknown>>('generate') ?? {};
    const options = {} as GenerateOptions;
    for (const kind of GENERATED_KINDS) {
        options[kind] = typeof value[kind] === 'boolean' ? value[kind] as boolean : true;
    }
    return options;
}

/** One line for the output channel and notifications. */
export function describeVerification(v: Verification | undefined): string {
    if (!v || v.passed === null || v.passed === undefined) {
        return v?.error ? `Verification did not run: ${v.error}.` : 'Verification did not run.';
    }
    const repaired = v.repairs?.length ? ` Repaired ${v.repairs.length} import(s).` : '';
    return v.passed
        ? `Verification passed: no new problems.${repaired}`
        : `Verification found ${v.newErrors ?? 0} new problem(s).${repaired}`;
}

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

/** Validates an edited plan sent by the webview: every planned file, mapped to a non-empty path. */
export function parseEditedMapping(data: unknown, planned: Record<string, string>): Record<string, string> | string {
    if (typeof data !== 'object' || data === null) {
        return 'Invalid plan.';
    }
    const record = data as Record<string, unknown>;
    const mapping: Record<string, string> = {};
    for (const source of Object.keys(planned)) {
        const destination = record[source];
        if (typeof destination !== 'string' || !destination.trim()) {
            return `Missing destination for ${source}.`;
        }
        mapping[source] = destination.trim().replace(/\\/g, '/');
    }
    return mapping;
}

const EXIT_CODE_MESSAGES: Record<number, string> = {
    1: 'The agent hit an unexpected error.',
    2: 'Discovery failed. Check that your API key is valid.',
    3: 'Planning or restructuring failed.',
    4: 'Generating documentation failed.',
};

/** `root/rel` if it stays inside root (no absolute paths or `..` escapes), else undefined. */
export function resolveInside(root: string, rel: string): string | undefined {
    if (!rel || path.isAbsolute(rel)) {
        return undefined;
    }
    const base = path.resolve(root);
    const full = path.resolve(base, rel);
    return full === base || !full.startsWith(base + path.sep) ? undefined : full;
}

/** Velora's work folder for a project (plans and run history), in extension storage. */
export function workDirFor(context: vscode.ExtensionContext, projectPath: string): string {
    const projectId = crypto.createHash('sha1').update(projectPath).digest('hex').slice(0, 12);
    const workDir = path.join(context.globalStorageUri.fsPath, 'runs', projectId);
    fs.mkdirSync(workDir, { recursive: true });
    return workDir;
}

/**
 * Prepares Python, starts the core, runs `action` with it and shuts it down.
 * Errors and cancellation become an Outcome; the API key goes only in the environment.
 */
async function withCore<T>(
    context: vscode.ExtensionContext,
    output: vscode.OutputChannel,
    apiKey: string | undefined,
    progress: vscode.Progress<{ message?: string }>,
    token: vscode.CancellationToken,
    action: (core: CoreClient) => Promise<T>,
): Promise<Outcome<T>> {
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

    const settings = providerSettings(apiKey);
    const core = new CoreClient({
        pythonPath,
        corePath: path.join(context.extensionPath, 'core'),
        cwd: context.globalStorageUri.fsPath,
        env: settings.env,
        onRequest: async (method, params) => {
            if (method !== 'llm/complete') {
                throw Object.assign(new Error(`Method not found: ${method}`), { code: -32601 });
            }
            const answer = await completeWithEditorModel(String(params.prompt ?? ''), token);
            output.appendLine(`>>> Editor model ${answer.model}: ${answer.inputTokens + answer.outputTokens} tokens`);
            return answer;
        },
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
        const info = await core.request<{ version: string; model: string }>('initialize', settings.params, token);
        output.appendLine(`>>> Velora core ${info.version}, model: ${isOffline() ? 'offline (no AI)' : info.model}`);
        const result = await action(core);
        await core.request('shutdown', {}, token).catch(() => undefined);
        return { status: 'success', result };
    } catch (error) {
        if (token.isCancellationRequested || error instanceof vscode.CancellationError) {
            output.appendLine('>>> Cancelled.');
            return { status: 'cancelled' };
        }
        if (error instanceof CoreError) {
            const exitCode = error.data?.exitCode;
            // Phase failures get a friendly summary; anything else keeps the core's own message.
            const known = exitCode !== undefined && exitCode > 1 ? EXIT_CODE_MESSAGES[exitCode] : undefined;
            output.appendLine(`>>> ${error.message}`);
            return { status: 'error', message: known ? `${known} ${error.message}` : error.message };
        }
        const message = error instanceof Error ? error.message : String(error);
        output.appendLine(`[ERROR] ${message}`);
        return { status: 'error', message };
    } finally {
        core.dispose();
    }
}

/** Step 1: analyse the project and build a plan. Nothing in the project changes. */
export async function planProject(
    context: vscode.ExtensionContext, output: vscode.OutputChannel, projectPath: string, input: AgentInput,
    apiKey: string | undefined, progress: vscode.Progress<{ message?: string }>, token: vscode.CancellationToken,
): Promise<Outcome<PlanResult>> {
    output.clear();
    output.show(true);
    output.appendLine(`>>> Velora: planning ${projectPath}`);
    const config = vscode.workspace.getConfiguration(SECTION);
    return withCore(context, output, apiKey, progress, token, core => core.request<PlanResult>('plan', {
        projectPath,
        workDir: workDirFor(context, projectPath),
        outputDir: path.join(projectPath, OUTPUT_DIR_NAME),
        persona: input.persona,
        painPoints: input.painPoints,
        useCases: input.useCases,
        successMetrics: input.successMetrics,
        runEntryPoints: config.get<boolean>('runEntryPoints') ?? false,
        offline: isOffline(),
        maxTokens: config.get<number>('maxTokensPerRun') ?? 10000,
    }, token));
}

/** Step 2: apply a reviewed (possibly edited) plan in copy or git-branch mode. */
export async function applyPlan(
    context: vscode.ExtensionContext, output: vscode.OutputChannel, projectPath: string, planId: string,
    fileMapping: Record<string, string> | undefined, mode: ApplyMode, apiKey: string | undefined,
    progress: vscode.Progress<{ message?: string }>, token: vscode.CancellationToken,
): Promise<Outcome<ApplyResult>> {
    output.appendLine('---------------------------------------------------');
    output.appendLine(`>>> Velora: applying plan ${planId} (${mode === 'git' ? 'git branch' : 'copy'} mode)`);
    const result = await withCore(context, output, apiKey, progress, token, core => core.request<ApplyResult>('apply', {
        planId, workDir: workDirFor(context, projectPath), fileMapping: fileMapping ?? null, mode,
        verify: verifyOptions(),
        generate: { ...generateOptions(), deepDocs: vscode.workspace.getConfiguration(SECTION).get('docs.depth') === 'deep' },
    }, token));
    if (result.status === 'success') {
        const r = result.result;
        const usage = r.offline ? 'offline, no AI used' : `AI usage: ${r.usage.totalTokens} tokens in ${r.usage.calls} call(s)`
            + (r.budget?.limit ? ` of a ${r.budget.limit}-token budget` : '');
        output.appendLine(`>>> Velora finished successfully! (${usage})`);
        output.appendLine(`>>> ${describeVerification(r.verification)}`);
    }
    return result;
}

/** The apply mode the review panel preselects (`velora.defaultMode`). */
export function defaultMode(): ApplyMode {
    return vscode.workspace.getConfiguration(SECTION).get<string>('defaultMode') === 'git' ? 'git' : 'copy';
}

/** One line for notifications and the output channel. */
export function describeDocsUpdate(r: DocsUpdateResult): string {
    if (!r.created.length && !r.updated.length) {
        return 'The docs are already up to date.';
    }
    const problems = r.docsCheck.problems.length;
    return `Docs updated: ${r.created.length} created, ${r.updated.length} updated.`
        + (problems ? ` The docs check found ${problems} problem(s).` : ' The docs check passed.');
}

/** Rebuilds Velora's docs in a project from its code (README, reference, data docs...). Nothing moves. */
export async function updateDocs(
    context: vscode.ExtensionContext, output: vscode.OutputChannel, projectPath: string, apiKey: string | undefined,
    progress: vscode.Progress<{ message?: string }>, token: vscode.CancellationToken,
): Promise<Outcome<DocsUpdateResult>> {
    output.show(true);
    output.appendLine(`>>> Velora: updating the docs in ${projectPath}`);
    const generate = generateOptions();
    const result = await withCore(context, output, apiKey, progress, token, core => core.request<DocsUpdateResult>(
        'updateDocs', {
            projectPath, workDir: workDirFor(context, projectPath), offline: isOffline(),
            deep: vscode.workspace.getConfiguration(SECTION).get('docs.depth') === 'deep',
            turnedOff: DOCS_KINDS.filter(kind => !generate[kind]),
        }, token));
    if (result.status === 'success') {
        output.appendLine(`>>> ${describeDocsUpdate(result.result)}`);
    }
    return result;
}

/**
 * Places new files in a project Velora already restructured. With dryRun only the
 * placements come back; otherwise the chosen ones are applied (a commit on a new branch in a
 * clean git repository, else in place with backups) and verified. Repairs are local (no AI).
 */
export async function syncProject(
    context: vscode.ExtensionContext, output: vscode.OutputChannel, projectPath: string, dryRun: boolean,
    placements: Record<string, string> | undefined,
    progress: vscode.Progress<{ message?: string }>, token: vscode.CancellationToken,
): Promise<Outcome<SyncResult>> {
    output.show(true);
    output.appendLine(`>>> Velora: ${dryRun ? 'looking for new files in' : 'placing new files in'} ${projectPath}`);
    const result = await withCore(context, output, undefined, progress, token, core => core.request<SyncResult>('sync', {
        projectPath, workDir: workDirFor(context, projectPath), dryRun, placements: placements ?? null,
        verify: verifyOptions(), offline: true,
    }, token));
    if (result.status === 'success' && result.result.applied) {
        output.appendLine(`>>> ${describeVerification(result.result.verification)}`);
    }
    return result;
}

/** Check the last run's result again against the original project (read-only). */
export async function verifyRun(
    context: vscode.ExtensionContext, output: vscode.OutputChannel, projectPath: string, runId: string | undefined,
    progress: vscode.Progress<{ message?: string }>, token: vscode.CancellationToken,
): Promise<Outcome<Verification & { runId: string }>> {
    output.show(true);
    output.appendLine(`>>> Velora: verifying ${runId ?? 'the last run'}`);
    const result = await withCore(context, output, undefined, progress, token, core =>
        core.request<Verification & { runId: string }>('verify', {
            workDir: workDirFor(context, projectPath), runId: runId ?? null, verify: verifyOptions(),
        }, token));
    if (result.status === 'success') {
        output.appendLine(`>>> ${describeVerification(result.result)}`);
    }
    return result;
}

/** Undo a run (the last one by default): remove the output folder or delete the git branch. */
export async function undoRun(
    context: vscode.ExtensionContext, output: vscode.OutputChannel, projectPath: string, runId: string | undefined,
    progress: vscode.Progress<{ message?: string }>, token: vscode.CancellationToken,
): Promise<Outcome<{ runId: string; mode: ApplyMode; detail: string }>> {
    output.appendLine(`>>> Velora: undoing ${runId ?? 'the last run'}`);
    return withCore(context, output, undefined, progress, token, core => core.request('undo', {
        workDir: workDirFor(context, projectPath), runId: runId ?? null,
    }, token));
}
