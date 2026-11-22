import * as assert from 'assert';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import * as vscode from 'vscode';
import { parseAgentInput } from '../agentRunner';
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
        for (const id of ['velora.start', 'velora.setApiKey', 'ai-project-refactorer.start', 'ai-project-refactorer.setApiKey']) {
            assert.ok(commands.includes(id), `${id} should be registered`);
        }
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
            fs.rmSync(tmp, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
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
