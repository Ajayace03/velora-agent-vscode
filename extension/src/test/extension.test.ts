import * as assert from 'assert';
import { execFileSync } from 'child_process';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import * as vscode from 'vscode';
import {
    DocsUpdateResult, GENERATED_KINDS, defaultMode, describeDocsUpdate, describeVerification, generateOptions,
    parseAgentInput, parseEditedMapping, providerSettings, resolveInside, verifyOptions,
} from '../agentRunner';
import { McpRegistration, addToMcpConfig, editorMcpConfigFile, manualConfig, serverCommand } from '../mcp';
import { noEditorModelsMessage } from '../editorModels';
import { CoreClient, CoreError } from '../coreClient';
import { LEGACY_SECTION, SECTION, migrateLegacySettings } from '../settings';

const EXTENSION_ID = 'cryptarchs.velora';

const veloraTabs = () => vscode.window.tabGroups.all
    .flatMap(group => group.tabs)
    .filter(tab => tab.input instanceof vscode.TabInputWebview
        && tab.input.viewType.endsWith('aiProjectRefactorer'));

async function waitFor(condition: () => boolean, timeoutMs = 3000): Promise<void> {
    for (let waited = 0; waited < timeoutMs && !condition(); waited += 100) {
        await new Promise(resolve => setTimeout(resolve, 100));
    }
}

suite('Velora extension', () => {
    test('activates and registers its commands, including the 1.x IDs', async () => {
        const extension = vscode.extensions.getExtension(EXTENSION_ID);
        assert.ok(extension, `${EXTENSION_ID} should be installed in the test instance`);
        await extension.activate();

        const commands = await vscode.commands.getCommands(true);
        for (const id of ['velora.start', 'velora.setApiKey', 'velora.undo', 'velora.reviewChanges', 'velora.verify',
            'velora.setupMcp', 'velora.setOpenAIKey', 'velora.updateDocs', 'velora.sync', 'velora.openWalkthrough',
            'ai-project-refactorer.start', 'ai-project-refactorer.setApiKey']) {
            assert.ok(commands.includes(id), `${id} should be registered`);
        }
    });

    test('contributes a walkthrough whose pages are packaged', () => {
        const extension = vscode.extensions.getExtension(EXTENSION_ID)!;
        const walkthroughs = extension.packageJSON.contributes.walkthroughs as
            { id: string; steps: { id: string; media: { markdown: string } }[] }[];
        assert.strictEqual(walkthroughs[0].id, 'velora.gettingStarted');
        assert.deepStrictEqual(walkthroughs[0].steps.map(step => step.id),
            ['provider', 'restructure', 'review', 'keepCurrent', 'agents']);
        for (const step of walkthroughs[0].steps) {
            assert.ok(fs.existsSync(path.join(extension.extensionPath, step.media.markdown)), step.media.markdown);
        }
        const ignored = fs.readFileSync(path.join(extension.extensionPath, '.vscodeignore'), 'utf8');
        assert.ok(!/^media/m.test(ignored), 'media/ must be packaged');
    });

    test('opens a single form panel, also through the 1.x command ID', async () => {
        await vscode.commands.executeCommand('velora.start');
        await vscode.commands.executeCommand('ai-project-refactorer.start');
        await waitFor(() => veloraTabs().length > 0);
        assert.strictEqual(veloraTabs().length, 1,
            `tabs: ${JSON.stringify(vscode.window.tabGroups.all.flatMap(g => g.tabs).map(t => t.label))}`);
        await vscode.commands.executeCommand('workbench.action.closeAllEditors');
    });
});

suite('Settings migration', function () {
    this.timeout(10000);

    teardown(async () => {
        const legacy = vscode.workspace.getConfiguration(LEGACY_SECTION);
        const current = vscode.workspace.getConfiguration(SECTION);
        for (const key of ['runEntryPoints', 'pythonPath', 'model']) {
            await legacy.update(key, undefined, vscode.ConfigurationTarget.Global);
        }
        for (const key of ['runEntryPoints', 'pythonPath', 'model', 'customModel']) {
            await current.update(key, undefined, vscode.ConfigurationTarget.Global);
        }
    });

    test('moves 1.x settings to velora.* and removes the old entries', async () => {
        const legacy = vscode.workspace.getConfiguration(LEGACY_SECTION);
        await legacy.update('runEntryPoints', true, vscode.ConfigurationTarget.Global);
        await legacy.update('pythonPath', 'python', vscode.ConfigurationTarget.Global); // the old default

        const moved = await migrateLegacySettings();

        assert.deepStrictEqual([...moved].sort(), ['pythonPath', 'runEntryPoints']);
        const current = vscode.workspace.getConfiguration(SECTION);
        assert.strictEqual(current.inspect('runEntryPoints')?.globalValue, true);
        assert.strictEqual(current.inspect('pythonPath')?.globalValue, undefined, 'old default "python" is not copied');
        const after = vscode.workspace.getConfiguration(LEGACY_SECTION);
        assert.strictEqual(after.inspect('runEntryPoints')?.globalValue, undefined);
        assert.strictEqual(after.inspect('pythonPath')?.globalValue, undefined);
    });

    test('keeps a value already set under the new name', async () => {
        await vscode.workspace.getConfiguration(SECTION).update('model', 'gemini-4-carbon', vscode.ConfigurationTarget.Global);
        await vscode.workspace.getConfiguration(LEGACY_SECTION).update('model', 'gemini-2.5-flash', vscode.ConfigurationTarget.Global);

        await migrateLegacySettings();

        assert.strictEqual(vscode.workspace.getConfiguration(SECTION).inspect('model')?.globalValue, 'gemini-4-carbon');
    });

    test('skips the rerouted 1.x default model and moves unlisted models to customModel', async () => {
        const legacy = vscode.workspace.getConfiguration(LEGACY_SECTION);
        await legacy.update('model', 'gemini-2.5-flash', vscode.ConfigurationTarget.Global);
        await migrateLegacySettings();
        const current = vscode.workspace.getConfiguration(SECTION);
        assert.strictEqual(current.inspect('model')?.globalValue, undefined);
        assert.strictEqual(current.inspect('customModel')?.globalValue, undefined);

        await vscode.workspace.getConfiguration(LEGACY_SECTION).update('model', 'gemini-5-preview', vscode.ConfigurationTarget.Global);
        await migrateLegacySettings();
        const after = vscode.workspace.getConfiguration(SECTION);
        assert.strictEqual(after.inspect('customModel')?.globalValue, 'gemini-5-preview');
        assert.strictEqual(after.inspect('model')?.globalValue, undefined);
    });
});

suite('parseEditedMapping', () => {
    const planned = { 'a.py': 'src/a.py', 'b.csv': 'data/b.csv' };

    test('accepts a full mapping and normalises separators', () => {
        assert.deepStrictEqual(parseEditedMapping({ 'a.py': ' src\\pkg\\a.py ', 'b.csv': 'b.csv' }, planned),
            { 'a.py': 'src/pkg/a.py', 'b.csv': 'b.csv' });
    });

    test('rejects missing or empty destinations and extra junk is ignored', () => {
        assert.strictEqual(typeof parseEditedMapping({ 'a.py': 'x.py' }, planned), 'string');
        assert.strictEqual(typeof parseEditedMapping({ 'a.py': ' ', 'b.csv': 'b.csv' }, planned), 'string');
        assert.strictEqual(typeof parseEditedMapping(null, planned), 'string');
        assert.deepStrictEqual(parseEditedMapping({ ...planned, 'evil.py': '../x' }, planned), planned);
    });
});

suite('verification helpers', () => {
    test('resolveInside keeps paths inside the output folder', () => {
        const root = path.join(os.tmpdir(), 'velora-out');
        assert.strictEqual(resolveInside(root, 'src/a.py'), path.join(root, 'src', 'a.py'));
        assert.strictEqual(resolveInside(root, '../escape.py'), undefined);
        assert.strictEqual(resolveInside(root, 'src/../../escape.py'), undefined);
        assert.strictEqual(resolveInside(root, path.join(root, 'abs.py')), undefined);
        assert.strictEqual(resolveInside(root, ''), undefined);
    });

    test('verifyOptions reads velora.verify.* settings', async () => {
        const config = vscode.workspace.getConfiguration(SECTION);
        assert.deepStrictEqual(verifyOptions(), { importSmoke: false, runTests: false, typeChecker: 'auto', python: null });
        await config.update('verify.runTests', true, vscode.ConfigurationTarget.Global);
        await config.update('verify.typeChecker', 'off', vscode.ConfigurationTarget.Global);
        await config.update('verify.projectPython', '  /opt/py  ', vscode.ConfigurationTarget.Global);
        try {
            assert.deepStrictEqual(verifyOptions(), { importSmoke: false, runTests: true, typeChecker: 'off', python: '/opt/py' });
        } finally {
            for (const key of ['verify.runTests', 'verify.typeChecker', 'verify.projectPython']) {
                await config.update(key, undefined, vscode.ConfigurationTarget.Global);
            }
        }
    });

    test('generateOptions defaults every kind to on and ignores junk', async () => {
        const config = vscode.workspace.getConfiguration(SECTION);
        assert.ok(GENERATED_KINDS.every(kind => generateOptions()[kind] === true));
        await config.update('generate', { ci: false, agentsMd: 'no' }, vscode.ConfigurationTarget.Global);
        try {
            const options = generateOptions();
            assert.strictEqual(options.ci, false);
            assert.strictEqual(options.agentsMd, true);     // not a boolean: default
            assert.strictEqual(options.pyproject, true);
            assert.deepStrictEqual(Object.keys(options).sort(), [...GENERATED_KINDS].sort());
        } finally {
            await config.update('generate', undefined, vscode.ConfigurationTarget.Global);
        }
    });

    test('defaultMode reads velora.defaultMode', async () => {
        const config = vscode.workspace.getConfiguration(SECTION);
        assert.strictEqual(defaultMode(), 'copy');
        await config.update('defaultMode', 'git', vscode.ConfigurationTarget.Global);
        try {
            assert.strictEqual(defaultMode(), 'git');
        } finally {
            await config.update('defaultMode', undefined, vscode.ConfigurationTarget.Global);
        }
    });

    test('describeDocsUpdate', () => {
        const base: DocsUpdateResult = { runId: 'd1', projectPath: '/p', persona: 'Developer', created: ['a.md'],
            updated: ['README.md', 'b.md'], kept: [], docsCheck: { problems: [] }, deep: false,
            usage: { inputTokens: 0, outputTokens: 0, thinkingTokens: 0, totalTokens: 0, calls: 0 }, offline: true };
        assert.strictEqual(describeDocsUpdate(base), 'Docs updated: 1 created, 2 updated. The docs check passed.');
        assert.match(describeDocsUpdate({ ...base, docsCheck: { problems: [{ path: 'a', code: 'broken-link', message: 'x' }] } }),
            /found 1 problem/);
        assert.strictEqual(describeDocsUpdate({ ...base, runId: null, created: [], updated: [] }),
            'The docs are already up to date.');
    });

    test('describeVerification', () => {
        assert.strictEqual(describeVerification({ passed: true, repairs: [] }), 'Verification passed: no new problems.');
        assert.match(describeVerification({ passed: false, newErrors: 2, repairs: [
            { path: 'a.py', line: 1, statement: 'import b', target: 'pkg.b', source: 'local', reason: '' }] }),
        /2 new problem\(s\)\. Repaired 1 import/);
        assert.match(describeVerification({ passed: null, error: 'boom' }), /did not run: boom/);
        assert.strictEqual(describeVerification(undefined), 'Verification did not run.');
    });
});

suite('providers and MCP registration', () => {
    test('providerSettings for each provider', async () => {
        const config = vscode.workspace.getConfiguration(SECTION);
        assert.deepStrictEqual(providerSettings('g-key'),
            { params: { provider: 'gemini', model: 'gemini-4-hydrogen' },
                env: { GOOGLE_API_KEY: 'g-key', VELORA_SECRET_ENV: 'GOOGLE_API_KEY' } });
        await config.update('provider', 'openaiCompatible', vscode.ConfigurationTarget.Global);
        await config.update('openaiCompatible.baseUrl', ' http://localhost:11434/v1 ', vscode.ConfigurationTarget.Global);
        await config.update('openaiCompatible.model', 'qwen3', vscode.ConfigurationTarget.Global);
        try {
            assert.deepStrictEqual(providerSettings('o-key'), {
                params: { provider: 'openaiCompatible', baseUrl: 'http://localhost:11434/v1', model: 'qwen3' },
                env: { VELORA_OPENAI_API_KEY: 'o-key', GOOGLE_API_KEY: '', VELORA_SECRET_ENV: 'VELORA_OPENAI_API_KEY' } });
            await config.update('provider', 'editor', vscode.ConfigurationTarget.Global);
            assert.deepStrictEqual(providerSettings(undefined),
                { params: { provider: 'editor', model: null }, env: { GOOGLE_API_KEY: '' } });
        } finally {
            for (const key of ['provider', 'openaiCompatible.baseUrl', 'openaiCompatible.model']) {
                await config.update(key, undefined, vscode.ConfigurationTarget.Global);
            }
        }
    });

    test('the editor provider explains itself in each editor', () => {
        assert.match(noEditorModelsMessage('Cursor'), /Cursor doesn't share its AI models.*Agent.*MCP tools/s);
        assert.match(noEditorModelsMessage('Windsurf'), /Windsurf doesn't share/);
        assert.doesNotMatch(noEditorModelsMessage('Cursor'), /Copilot/);
        assert.match(noEditorModelsMessage('Visual Studio Code'), /Sign in to GitHub Copilot/);
    });

    test('Cursor and Windsurf MCP config files', () => {
        const home = path.join(os.tmpdir(), 'home');
        assert.strictEqual(editorMcpConfigFile('Cursor', home), path.join(home, '.cursor', 'mcp.json'));
        assert.strictEqual(editorMcpConfigFile('Windsurf', home), path.join(home, '.codeium', 'windsurf', 'mcp_config.json'));
        assert.strictEqual(editorMcpConfigFile('Visual Studio Code', home), undefined);
    });

    test('adding Velora to an MCP config keeps other servers and never breaks a file', () => {
        const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'velora-mcp-'));
        try {
            const file = path.join(dir, '.cursor', 'mcp.json');
            const server = { command: 'C:/venv/python.exe', args: ['-m', 'velora', 'mcp'], env: { PYTHONPATH: 'core' } };
            assert.strictEqual(addToMcpConfig(file, server), 'added');                 // creates the folder and file
            assert.strictEqual(addToMcpConfig(file, server), 'unchanged');
            fs.writeFileSync(file, JSON.stringify({ mcpServers: { other: { command: 'node', args: ['x.js'] }, velora: {} },
                theme: 'dark' }));
            assert.strictEqual(addToMcpConfig(file, server), 'updated');
            const config = JSON.parse(fs.readFileSync(file, 'utf8'));
            assert.deepStrictEqual(config.mcpServers.other, { command: 'node', args: ['x.js'] });   // kept
            assert.deepStrictEqual(config.mcpServers.velora, server);
            assert.strictEqual(config.theme, 'dark');
            assert.ok(fs.existsSync(`${file}.velora-backup`));
            fs.writeFileSync(file, '{ "mcpServers": { // hand-edited, not JSON');
            assert.throws(() => addToMcpConfig(file, server), /not valid JSON/);
            assert.strictEqual(fs.readFileSync(file, 'utf8'), '{ "mcpServers": { // hand-edited, not JSON');
        } finally {
            fs.rmSync(dir, { recursive: true, force: true });
        }
    });

    test('MCP server command and manual configuration', async () => {
        const extension = vscode.extensions.getExtension(EXTENSION_ID)!;
        const context = { extensionPath: extension.extensionPath,
            globalStorageUri: vscode.Uri.file(path.join(os.tmpdir(), 'velora-mcp-test')) } as vscode.ExtensionContext;
        const server = serverCommand(context);
        assert.deepStrictEqual(server.args, ['-m', 'velora', 'mcp']);
        assert.strictEqual(server.env.PYTHONPATH, path.join(extension.extensionPath, 'core'));
        const config = manualConfig(context);
        assert.ok(config.includes('"servers"') && config.includes('"mcpServers"') && config.includes('"type": "stdio"'));
        const lm = (vscode as unknown as { lm?: { registerMcpServerDefinitionProvider?: unknown } }).lm;
        const expected = typeof lm?.registerMcpServerDefinitionProvider === 'function' ? 'vscode' : 'manual';
        assert.strictEqual(McpRegistration.support(), expected);   // feature-detected, never assumed
    });
});

suite('parseAgentInput', () => {
    const valid = { persona: 'Developer', painPoints: ' messy ', useCases: 'src layout', successMetrics: 'clean' };

    test('accepts and trims valid input', () => {
        assert.deepStrictEqual(parseAgentInput(valid),
            { persona: 'Developer', painPoints: 'messy', useCases: 'src layout', successMetrics: 'clean' });
    });

    test('rejects unknown personas, empty or oversized fields, and non-objects', () => {
        assert.strictEqual(typeof parseAgentInput({ ...valid, persona: 'Hacker' }), 'string');
        assert.strictEqual(typeof parseAgentInput({ ...valid, useCases: '   ' }), 'string');
        assert.strictEqual(typeof parseAgentInput({ ...valid, painPoints: 'x'.repeat(2001) }), 'string');
        assert.strictEqual(typeof parseAgentInput({ ...valid, successMetrics: 42 }), 'string');
        assert.strictEqual(typeof parseAgentInput(null), 'string');
    });
});

// Talks to the real bundled core. Needs a Python with the core's dependencies:
// set VELORA_TEST_PYTHON to its path (skipped otherwise).
suite('CoreClient (real core)', function () {
    const pythonPath = process.env.VELORA_TEST_PYTHON;
    const corePath = path.join(__dirname, '..', '..', 'core');

    test('initialize, errors and shutdown over JSON-RPC', async function () {
        if (!pythonPath) {
            this.skip();
        }
        this.timeout(30000);
        const logs: string[] = [];
        const client = new CoreClient({
            pythonPath: pythonPath!, corePath, cwd: os.tmpdir(),
            env: { GOOGLE_API_KEY: '' },
            onStderr: line => logs.push(line),
        });
        try {
            const info = await client.request<{ name: string; protocolVersion: number; model: string }>('initialize', {});
            assert.strictEqual(info.name, 'velora');
            assert.strictEqual(info.protocolVersion, 1);
            assert.strictEqual(info.model, 'not configured');

            await assert.rejects(client.request('nope'), (error: unknown) =>
                error instanceof CoreError && error.code === -32601);
            await assert.rejects(client.request('run', { persona: 'Wizard' }), (error: unknown) =>
                error instanceof CoreError && error.code === -32602);

            assert.deepStrictEqual(await client.request('shutdown'), {});
        } finally {
            client.dispose();
        }
    });

    test('runs a full offline restructure (no API key, no AI calls)', async function () {
        if (!pythonPath) {
            this.skip();
        }
        this.timeout(120000);
        const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'velora-ext-'));
        const project = path.join(tmp, 'homework');
        fs.mkdirSync(project);
        fs.writeFileSync(path.join(project, 'main.py'),
            'import helpers\n\nif __name__ == "__main__":\n    print(helpers.greet())\n');
        fs.writeFileSync(path.join(project, 'helpers.py'), 'def greet():\n    return "hi"\n');
        fs.writeFileSync(path.join(project, 'scores.csv'), 'a,b\n1,2\n');

        const progress: string[] = [];
        // cwd outside `tmp`: Windows cannot delete a folder a running process is in.
        const client = new CoreClient({
            pythonPath: pythonPath!, corePath, cwd: os.tmpdir(), env: { GOOGLE_API_KEY: '' },
            onNotification: (method, params) => { if (method === 'progress') { progress.push(String(params.status)); } },
        });
        try {
            await client.request('initialize', {});
            const result = await client.request<{ usage: { calls: number }; health: { before: number; after: number };
                issues: string[]; offline: boolean; outputPath: string }>('run', {
                projectPath: project, workDir: path.join(tmp, 'work'), persona: 'Student',
                painPoints: 'messy', useCases: 'tidy', runEntryPoints: true, offline: true,
            });
            assert.strictEqual(result.offline, true);
            assert.strictEqual(result.usage.calls, 0);
            assert.deepStrictEqual(result.issues, []);
            assert.ok(result.health.after >= result.health.before, JSON.stringify(result.health));
            assert.ok(fs.existsSync(path.join(result.outputPath, 'src', 'main.py')));
            assert.ok(fs.existsSync(path.join(result.outputPath, 'data', 'scores.csv')));
            assert.strictEqual(progress[progress.length - 1], 'Complete');
            await client.request('shutdown');
        } finally {
            client.dispose();
            removeTemp(tmp);
        }
    });

    /** Deletes a temp folder; git's object files are read-only on Windows, so clear that first. */
    function removeTemp(folder: string) {
        const makeWritable = (p: string) => {
            for (const entry of fs.readdirSync(p, { withFileTypes: true })) {
                const full = path.join(p, entry.name);
                if (entry.isDirectory()) {
                    makeWritable(full);
                } else {
                    fs.chmodSync(full, 0o666);
                }
            }
        };
        try {
            makeWritable(folder);
        } catch {
            // best effort
        }
        fs.rmSync(folder, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
    }

    /** A small project in a fresh temp folder; returns its paths. */
    function makeProject() {
        const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'velora-ext-'));
        const project = path.join(tmp, 'homework');
        fs.mkdirSync(project);
        fs.writeFileSync(path.join(project, 'main.py'),
            'import helpers\n\nif __name__ == "__main__":\n    print(helpers.greet())\n');
        fs.writeFileSync(path.join(project, 'helpers.py'), 'def greet():\n    return "hi"\n');
        fs.writeFileSync(path.join(project, 'scores.csv'), 'a,b\n1,2\n');
        return { tmp, project, work: path.join(tmp, 'work') };
    }

    test('plan, apply an edited plan, then undo (copy mode)', async function () {
        if (!pythonPath) {
            this.skip();
        }
        this.timeout(120000);
        const { tmp, project, work } = makeProject();
        const client = new CoreClient({ pythonPath: pythonPath!, corePath, cwd: os.tmpdir(), env: { GOOGLE_API_KEY: '' } });
        try {
            await client.request('initialize', {});
            const plan = await client.request<{ planId: string; fileMapping: Record<string, string> }>('plan', {
                projectPath: project, workDir: work, persona: 'Student', painPoints: 'messy', useCases: 'tidy', offline: true,
            });
            assert.ok(!fs.existsSync(path.join(project, 'structured_project')), 'planning must not write anything');
            const edited = { ...plan.fileMapping, 'scores.csv': 'data/results/scores.csv' };
            const applied = await client.request<{ runId: string; outputPath: string; changes: unknown[];
                verification: { passed: boolean; checks: { name: string }[] };
                generated: { path: string; status: string }[] }>('apply', {
                planId: plan.planId, workDir: work, fileMapping: edited, mode: 'copy', verify: { typeChecker: 'off' },
                generate: { preCommit: false },
            });
            const generated = Object.fromEntries(applied.generated.map(g => [g.path, g.status]));
            assert.strictEqual(generated['pyproject.toml'], 'created');
            assert.strictEqual(generated['.pre-commit-config.yaml'], 'skipped');
            assert.ok(fs.existsSync(path.join(applied.outputPath, 'pyproject.toml')));
            assert.ok(fs.existsSync(path.join(applied.outputPath, 'AGENTS.md')));
            assert.ok(fs.existsSync(path.join(applied.outputPath, 'data', 'results', 'scores.csv')));
            assert.strictEqual(applied.verification.passed, true);
            assert.ok(applied.verification.checks.some(c => c.name === 'imports'));
            const verified = await client.request<{ runId: string; passed: boolean }>('verify', { workDir: work });
            assert.strictEqual(verified.runId, applied.runId);
            assert.strictEqual(verified.passed, true);
            const undone = await client.request<{ runId: string }>('undo', { workDir: work });
            assert.strictEqual(undone.runId, applied.runId);
            assert.ok(!fs.existsSync(path.join(project, 'structured_project')));
            await client.request('shutdown');
        } finally {
            client.dispose();
            removeTemp(tmp);
        }
    });

    test('sync places a new file and updateDocs refreshes the docs; both undo', async function () {
        if (!pythonPath) {
            this.skip();
        }
        this.timeout(180000);
        const { tmp, project, work } = makeProject();
        const outWork = path.join(tmp, 'out-work');
        const client = new CoreClient({ pythonPath: pythonPath!, corePath, cwd: os.tmpdir(), env: { GOOGLE_API_KEY: '' } });
        try {
            await client.request('initialize', {});
            const plan = await client.request<{ planId: string }>('plan', {
                projectPath: project, workDir: work, persona: 'Student', painPoints: 'messy', useCases: 'tidy', offline: true,
            });
            const applied = await client.request<{ outputPath: string }>('apply', {
                planId: plan.planId, workDir: work, mode: 'copy', verify: { typeChecker: 'off' },
            });
            const output = applied.outputPath;
            fs.writeFileSync(path.join(output, 'extra.py'), 'def more():\n    return 2\n');
            const dry = await client.request<{ placements: Record<string, string>; applied: boolean }>('sync', {
                projectPath: output, workDir: outWork, dryRun: true,
            });
            assert.deepStrictEqual(Object.keys(dry.placements), ['extra.py']);
            assert.strictEqual(dry.applied, false);
            const synced = await client.request<{ placements: Record<string, string>; mode: string; runId: string }>('sync', {
                projectPath: output, workDir: outWork, placements: dry.placements, verify: { typeChecker: 'off' },
            });
            assert.strictEqual(synced.mode, 'inplace');
            assert.ok(fs.existsSync(path.join(output, synced.placements['extra.py'])));
            const docs = await client.request<DocsUpdateResult>('updateDocs', { projectPath: output, workDir: outWork, offline: true });
            assert.ok(docs.updated.includes('README.md'), JSON.stringify(docs));
            assert.deepStrictEqual(docs.docsCheck.problems, []);
            await client.request('undo', { workDir: outWork });
            await client.request('undo', { workDir: outWork });
            assert.ok(fs.existsSync(path.join(output, 'extra.py')), 'undo moves the file back');
            await client.request('shutdown');
        } finally {
            client.dispose();
            removeTemp(tmp);
        }
    });

    test('git-branch mode commits on a new branch and undo restores the original', async function () {
        if (!pythonPath) {
            this.skip();
        }
        this.timeout(120000);
        const { tmp, project, work } = makeProject();
        const env = { ...process.env, GIT_AUTHOR_NAME: 'T', GIT_AUTHOR_EMAIL: 't@example.invalid',
            GIT_COMMITTER_NAME: 'T', GIT_COMMITTER_EMAIL: 't@example.invalid' };
        const git = (...args: string[]) => execFileSync('git', ['-C', project, ...args], { env, encoding: 'utf8' }).trim();
        git('init', '-q', '-b', 'main');
        git('add', '-A');
        git('commit', '-q', '-m', 'initial');
        const client = new CoreClient({ pythonPath: pythonPath!, corePath, cwd: os.tmpdir(), env: { ...env, GOOGLE_API_KEY: '' } });
        try {
            await client.request('initialize', {});
            const plan = await client.request<{ planId: string; git: { clean: boolean } }>('plan', {
                projectPath: project, workDir: work, persona: 'Student', painPoints: 'messy', useCases: 'tidy', offline: true,
            });
            assert.strictEqual(plan.git.clean, true);
            const applied = await client.request<{ branch: string; commit: string; verification: { passed: boolean } }>('apply', {
                planId: plan.planId, workDir: work, mode: 'git', verify: { typeChecker: 'off' },
            });
            assert.strictEqual(applied.verification.passed, true);
            assert.strictEqual(git('rev-parse', '--abbrev-ref', 'HEAD'), applied.branch);
            assert.ok(fs.existsSync(path.join(project, 'src', 'main.py')));
            assert.strictEqual(git('status', '--porcelain'), '');
            await client.request('undo', { workDir: work });
            assert.strictEqual(git('rev-parse', '--abbrev-ref', 'HEAD'), 'main');
            assert.ok(fs.existsSync(path.join(project, 'main.py')));
            assert.ok(!git('branch', '--list').includes('velora/'));
            await client.request('shutdown');
        } finally {
            client.dispose();
            removeTemp(tmp);
        }
    });

    test('the core asks the extension for editor-model completions', async function () {
        if (!pythonPath) {
            this.skip();
        }
        this.timeout(120000);
        const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'velora-ext-'));
        const project = path.join(tmp, 'clusters');
        fs.mkdirSync(project);
        for (let c = 0; c < 3; c++) {      // related modules that need folder decisions
            for (let i = 0; i < 4; i++) {
                fs.writeFileSync(path.join(project, `c${c}_m${i}.py`),
                    `${i ? `import c${c}_m${i - 1}\n` : ''}def work_${c}_${i}():\n    return ${i}\n`);
            }
        }
        const prompts: string[] = [];
        const client = new CoreClient({
            pythonPath: pythonPath!, corePath, cwd: os.tmpdir(), env: { GOOGLE_API_KEY: '' },
            onRequest: async (method, params) => {
                assert.strictEqual(method, 'llm/complete');
                prompts.push(String(params.prompt));
                const answer = String(params.prompt).includes('GROUPS')
                    ? { folders: [{ folder: 'src/clusters/zero', groups: ['g1'], reason: 'First cluster.' }] }
                    : { description: 'Clusters.', features: [], folder_purposes: [], workflow_overview: '' };
                return { text: JSON.stringify(answer), model: 'fake-editor-model', inputTokens: 5, outputTokens: 5 };
            },
        });
        try {
            await client.request('initialize', { provider: 'editor' });
            const plan = await client.request<{ source: string; fileMapping: Record<string, string> }>('plan', {
                projectPath: project, workDir: path.join(tmp, 'work'), persona: 'Developer', painPoints: 'messy',
                useCases: 'tidy', offline: false, maxTokens: 0,
            });
            assert.strictEqual(plan.source, 'ai');
            assert.ok(Object.values(plan.fileMapping).some(dst => dst.startsWith('src/clusters/zero/')), JSON.stringify(plan.fileMapping));
            assert.ok(prompts.length >= 1 && !prompts[0].includes('return 0'), 'prompts never contain file bodies');
            await client.request('shutdown');
        } finally {
            client.dispose();
            removeTemp(tmp);
        }
    });

    test('the bundled core serves MCP', async function () {
        if (!pythonPath) {
            this.skip();
        }
        this.timeout(60000);
        const { spawn } = await import('child_process');
        const child = spawn(pythonPath!, ['-m', 'velora', 'mcp'], {
            env: { ...process.env, PYTHONPATH: corePath, PYTHONIOENCODING: 'utf-8' }, windowsHide: true });
        const lines: string[] = [];
        let buffer = '';
        child.stdout.on('data', (data: Buffer) => {
            buffer += data.toString('utf8');
            const parts = buffer.split('\n');
            buffer = parts.pop() ?? '';
            lines.push(...parts.filter(Boolean));
        });
        const send = (message: object) => child.stdin.write(JSON.stringify(message) + '\n');
        try {
            send({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-11-25', capabilities: {},
                clientInfo: { name: 'test', version: '1' } } });
            send({ jsonrpc: '2.0', method: 'notifications/initialized' });
            send({ jsonrpc: '2.0', id: 2, method: 'tools/list' });
            await waitFor(() => lines.length >= 2, 30000);
            const [init, list] = lines.map(line => JSON.parse(line));
            assert.strictEqual(init.result.protocolVersion, '2025-11-25');
            assert.strictEqual(init.result.serverInfo.name, 'velora');
            assert.ok(list.result.tools.some((t: { name: string }) => t.name === 'velora_analyze'));
        } finally {
            child.kill();
        }
    });

    test('cancelling a request stops the core', async function () {
        if (!pythonPath) {
            this.skip();
        }
        this.timeout(30000);
        const client = new CoreClient({ pythonPath: pythonPath!, corePath, cwd: os.tmpdir() });
        const source = new vscode.CancellationTokenSource();
        const pending = client.request('initialize', {}, source.token);
        source.cancel();
        await assert.rejects(pending, (error: unknown) => error instanceof vscode.CancellationError);
        await assert.rejects(client.request('initialize'), /not running|stopped/);
        client.dispose();
    });
});
