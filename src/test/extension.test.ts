import * as assert from 'assert';
import * as vscode from 'vscode';
import { parseAgentInput } from '../agentRunner';

const EXTENSION_ID = 'cryptarchs.velora';

suite('Velora extension', () => {
    test('activates and registers its commands', async () => {
        const extension = vscode.extensions.getExtension(EXTENSION_ID);
        assert.ok(extension, `${EXTENSION_ID} should be installed in the test instance`);
        await extension.activate();

        const commands = await vscode.commands.getCommands(true);
        assert.ok(commands.includes('ai-project-refactorer.start'));
        assert.ok(commands.includes('ai-project-refactorer.setApiKey'));
    });

    test('opens a single form panel', async () => {
        const veloraTabs = () => vscode.window.tabGroups.all
            .flatMap(group => group.tabs)
            .filter(tab => tab.input instanceof vscode.TabInputWebview
                && tab.input.viewType.endsWith('aiProjectRefactorer'));

        await vscode.commands.executeCommand('ai-project-refactorer.start');
        await vscode.commands.executeCommand('ai-project-refactorer.start');
        // Tabs are registered asynchronously; wait up to 3 seconds for them to appear.
        for (let i = 0; i < 30 && veloraTabs().length === 0; i++) {
            await new Promise(resolve => setTimeout(resolve, 100));
        }
        assert.strictEqual(veloraTabs().length, 1,
            `tabs: ${JSON.stringify(vscode.window.tabGroups.all.flatMap(g => g.tabs).map(t => t.label))}`);
        await vscode.commands.executeCommand('workbench.action.closeAllEditors');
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
