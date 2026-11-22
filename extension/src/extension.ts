// src/extension.ts
import * as vscode from 'vscode';
import * as fs from 'fs';
import * as path from 'path';
import { getApiKey, promptForApiKey } from './apiKey';
import { OUTPUT_DIR_NAME, OUTPUT_MARKER, RunOutcome, isOffline, parseAgentInput, runAgent } from './agentRunner';
import { migrateLegacySettings } from './settings';
import { getWebviewContent } from './webview';

let outputChannel: vscode.OutputChannel;
let currentPanel: vscode.WebviewPanel | undefined;
let isRunning = false;

/** Velora 1.x command IDs, still registered so existing keybindings keep working. */
const LEGACY_COMMANDS: Record<string, string> = {
    'ai-project-refactorer.start': 'velora.start',
    'ai-project-refactorer.setApiKey': 'velora.setApiKey',
};

export function activate(context: vscode.ExtensionContext) {
    outputChannel = vscode.window.createOutputChannel('Velora AI Agent');
    const commands: Record<string, () => unknown> = {
        'velora.start': () => showPanel(context),
        'velora.setApiKey': async () => {
            if (await promptForApiKey(context, true)) {
                vscode.window.showInformationMessage('Velora: Google API key saved.');
            }
        },
    };
    context.subscriptions.push(outputChannel);
    for (const [id, handler] of Object.entries(commands)) {
        context.subscriptions.push(vscode.commands.registerCommand(id, handler));
    }
    for (const [legacyId, id] of Object.entries(LEGACY_COMMANDS)) {
        context.subscriptions.push(vscode.commands.registerCommand(legacyId, () => vscode.commands.executeCommand(id)));
    }

    // Move `ai-project-refactorer.*` settings to `velora.*` (runs in the background).
    void migrateLegacySettings().then(moved => {
        if (moved.length) {
            outputChannel.appendLine(`Moved settings to the "velora" section: ${[...new Set(moved)].join(', ')}`);
        }
    });
}

function postToPanel(message: unknown) {
    currentPanel?.webview.postMessage(message);
}

function showPanel(context: vscode.ExtensionContext) {
    if (currentPanel) {
        currentPanel.reveal(vscode.ViewColumn.One);
        return;
    }
    currentPanel = vscode.window.createWebviewPanel(
        'aiProjectRefactorer',
        'Velora AI Agent',
        vscode.ViewColumn.One,
        { enableScripts: true, retainContextWhenHidden: true, localResourceRoots: [] },
    );
    currentPanel.iconPath = vscode.Uri.joinPath(context.extensionUri, 'images', 'icon.png');
    currentPanel.webview.html = getWebviewContent(currentPanel.webview);
    currentPanel.onDidDispose(() => { currentPanel = undefined; }, undefined, context.subscriptions);
    currentPanel.webview.onDidReceiveMessage(async message => {
        if (message?.command === 'ready') {
            postToPanel({ command: 'set-running', running: isRunning });
        } else if (message?.command === 'submit') {
            await handleSubmit(context, message.data);
        }
    }, undefined, context.subscriptions);
}

async function pickProjectFolder(): Promise<string | undefined> {
    const folders = vscode.workspace.workspaceFolders;
    if (!folders?.length) {
        vscode.window.showErrorMessage('Velora: open your project folder first (File > Open Folder).');
        return undefined;
    }
    if (folders.length === 1) {
        return folders[0].uri.fsPath;
    }
    const folder = await vscode.window.showWorkspaceFolderPick({ placeHolder: 'Which project should Velora restructure?' });
    return folder?.uri.fsPath;
}

/** Confirms replacing an earlier Velora output; refuses to touch any other folder. */
async function confirmOutputFolder(projectPath: string): Promise<boolean> {
    const outputDir = path.join(projectPath, OUTPUT_DIR_NAME);
    if (!fs.existsSync(outputDir) || fs.readdirSync(outputDir).length === 0) {
        return true;
    }
    if (!fs.existsSync(path.join(outputDir, OUTPUT_MARKER))) {
        vscode.window.showErrorMessage(
            `Velora: "${OUTPUT_DIR_NAME}" already exists in this project and was not created by Velora. ` +
            'Rename or move it, then run again.');
        return false;
    }
    const choice = await vscode.window.showWarningMessage(
        `Replace the previous Velora output in "${OUTPUT_DIR_NAME}"?`,
        { modal: true, detail: 'Your original project files are not changed.' },
        'Replace');
    return choice === 'Replace';
}

async function handleSubmit(context: vscode.ExtensionContext, data: unknown) {
    if (isRunning) {
        vscode.window.showWarningMessage('Velora is already running.');
        return;
    }
    const input = parseAgentInput(data);
    if (typeof input === 'string') {
        postToPanel({ command: 'validation-error', message: input });
        return;
    }
    if (!vscode.workspace.isTrusted) {
        vscode.window.showErrorMessage('Velora: trust this workspace first. The agent reads and copies its files.');
        return;
    }
    const projectPath = await pickProjectFolder();
    if (!projectPath) {
        return;
    }
    // Offline mode plans without AI, so it needs no key.
    const apiKey = isOffline() ? undefined : await getApiKey(context);
    if (!isOffline() && !apiKey) {
        vscode.window.showErrorMessage('Velora needs a Google Gemini API key. Run "Velora: Set Google API Key", ' +
            'or set "Velora: Provider" to offline to restructure without AI.');
        return;
    }
    if (!(await confirmOutputFolder(projectPath))) {
        return;
    }

    isRunning = true;
    postToPanel({ command: 'set-running', running: true });
    let outcome: RunOutcome;
    try {
        outcome = await vscode.window.withProgress({
            location: vscode.ProgressLocation.Notification,
            title: 'Velora',
            cancellable: true,
        }, (progress, token) => runAgent(context, outputChannel, projectPath, input, apiKey, progress, token));
    } catch (error) {
        outcome = { status: 'error', message: error instanceof Error ? error.message : String(error) };
    }
    isRunning = false;
    postToPanel({ command: 'run-finished', outcome });

    if (outcome.status === 'success') {
        const issues = outcome.issues.length
            ? ` Smoke tests reported ${outcome.issues.length} issue(s); see the output for details.`
            : '';
        const health = outcome.health ? ` Health score ${outcome.health.before} → ${outcome.health.after}.` : '';
        const warnings = outcome.warnings?.length
            ? ` ${outcome.warnings.length} data-file path(s) in your code may need updating (see the output).`
            : '';
        const choice = await vscode.window.showInformationMessage(
            `Velora finished! Your restructured project is in "${OUTPUT_DIR_NAME}".${health}${issues}${warnings}`,
            'Reveal in Explorer', 'Open in New Window');
        const uri = vscode.Uri.file(outcome.outputPath);
        if (choice === 'Reveal in Explorer') {
            await vscode.commands.executeCommand('revealInExplorer', uri);
        } else if (choice === 'Open in New Window') {
            await vscode.commands.executeCommand('vscode.openFolder', uri, { forceNewWindow: true });
        }
    } else if (outcome.status === 'cancelled') {
        vscode.window.showInformationMessage('Velora was cancelled.');
    } else {
        vscode.window.showErrorMessage(`Velora: ${outcome.message}`);
    }
}

export function deactivate() {
    // Disposables registered in activate() are cleaned up by VS Code.
}
