import * as vscode from 'vscode';

const SECRET_ID = 'velora.googleApiKey';
import { LEGACY_SECTION as SECTION } from './settings';
const LEGACY_SETTING = 'googleApiKey';

/**
 * Moves a key saved in the old plain-text setting into VS Code's secure storage and
 * removes it from settings.json (which may be synced or committed).
 */
async function migrateLegacySetting(context: vscode.ExtensionContext): Promise<string | undefined> {
    const config = vscode.workspace.getConfiguration(SECTION);
    const info = config.inspect<string>(LEGACY_SETTING);
    const value = (info?.workspaceFolderValue || info?.workspaceValue || info?.globalValue || '').trim();
    if (!value) {
        return undefined;
    }
    await context.secrets.store(SECRET_ID, value);

    const targets: [vscode.ConfigurationTarget, unknown][] = [
        [vscode.ConfigurationTarget.Global, info?.globalValue],
        [vscode.ConfigurationTarget.Workspace, info?.workspaceValue],
    ];
    for (const [target, current] of targets) {
        if (current !== undefined) {
            await Promise.resolve(config.update(LEGACY_SETTING, undefined, target)).catch(() => undefined);
        }
    }
    vscode.window.showInformationMessage(
        'Velora moved your Google API key from settings.json to VS Code\'s secure storage.');
    return value;
}

/** Asks for the key and stores it. With allowClear, an empty entry deletes the stored key. */
export async function promptForApiKey(context: vscode.ExtensionContext, allowClear = false): Promise<string | undefined> {
    const key = await vscode.window.showInputBox({
        title: 'Velora: Google Gemini API Key',
        prompt: allowClear
            ? 'Enter your Google Gemini API key, or leave empty to remove the stored key. It is kept in VS Code\'s secure storage.'
            : 'Enter your Google Gemini API key (free from aistudio.google.com/apikey). It is kept in VS Code\'s secure storage.',
        password: true,
        ignoreFocusOut: true,
        validateInput: value => (!allowClear && !value.trim() ? 'The API key cannot be empty.' : undefined),
    });
    if (key === undefined) {
        return undefined; // Dismissed.
    }
    if (!key.trim()) {
        await context.secrets.delete(SECRET_ID);
        vscode.window.showInformationMessage('Velora: removed the stored Google API key.');
        return undefined;
    }
    await context.secrets.store(SECRET_ID, key.trim());
    return key.trim();
}

/** Returns the stored key, migrating the old setting or asking the user if needed. */
export async function getApiKey(context: vscode.ExtensionContext): Promise<string | undefined> {
    return (await context.secrets.get(SECRET_ID))
        ?? (await migrateLegacySetting(context))
        ?? (await promptForApiKey(context));
}

const OPENAI_SECRET_ID = 'velora.openaiCompatibleApiKey';

/** The stored key for the OpenAI-compatible provider (local servers usually need none). */
export async function getOpenAIKey(context: vscode.ExtensionContext): Promise<string | undefined> {
    return (await context.secrets.get(OPENAI_SECRET_ID)) || undefined;
}

/** Asks for the OpenAI-compatible key; an empty entry removes it. */
export async function promptForOpenAIKey(context: vscode.ExtensionContext): Promise<void> {
    const key = await vscode.window.showInputBox({
        title: 'Velora: OpenAI-Compatible API Key',
        prompt: 'API key for velora.openaiCompatible.baseUrl, or leave empty to remove it (local servers such as '
            + 'Ollama need none). It is kept in VS Code\'s secure storage.',
        password: true,
        ignoreFocusOut: true,
    });
    if (key === undefined) {
        return;
    }
    if (key.trim()) {
        await context.secrets.store(OPENAI_SECRET_ID, key.trim());
        vscode.window.showInformationMessage('Velora: OpenAI-compatible API key saved.');
    } else {
        await context.secrets.delete(OPENAI_SECRET_ID);
        vscode.window.showInformationMessage('Velora: removed the OpenAI-compatible API key.');
    }
}
