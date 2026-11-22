import * as vscode from 'vscode';

/** Settings section for Velora 2.0 (`velora.*`). */
export const SECTION = 'velora';

/** Velora 1.x settings section. */
export const LEGACY_SECTION = 'ai-project-refactorer';

/** Settings renamed from `ai-project-refactorer.<key>` to `velora.<key>`. */
const RENAMED_KEYS = ['pythonPath', 'model', 'runEntryPoints'] as const;

/** Models offered in the `velora.model` dropdown (keep in sync with package.json). */
export const LISTED_MODELS = ['gemini-4-hydrogen', 'gemini-3.5-flash-lite', 'gemini-3.8-flash', 'gemini-4-argon', 'gemini-4-carbon'];

/**
 * Copies values set under the old `ai-project-refactorer.*` names to `velora.*` and
 * removes the old entries, for user and workspace settings. Values already set under
 * the new name win. Returns the keys that were moved.
 */
export async function migrateLegacySettings(): Promise<string[]> {
    const legacy = vscode.workspace.getConfiguration(LEGACY_SECTION);
    const current = vscode.workspace.getConfiguration(SECTION);
    const moved: string[] = [];

    for (const key of RENAMED_KEYS) {
        const oldInfo = legacy.inspect(key);
        const levels: [vscode.ConfigurationTarget, 'globalValue' | 'workspaceValue'][] = [
            [vscode.ConfigurationTarget.Global, 'globalValue'],
            [vscode.ConfigurationTarget.Workspace, 'workspaceValue'],
        ];
        for (const [target, level] of levels) {
            const oldValue = oldInfo?.[level];
            if (oldValue === undefined) {
                continue;
            }
            // A model not in the dropdown goes to velora.customModel.
            const newKey = key === 'model' && !LISTED_MODELS.includes(String(oldValue)) ? 'customModel' : key;
            const newValue = current.inspect(newKey)?.[level];
            try {
                if (newValue === undefined && !isOldDefault(key, oldValue)) {
                    await current.update(newKey, oldValue, target);
                }
                await legacy.update(key, undefined, target);
                moved.push(key);
            } catch {
                // A read-only settings file must not block activation.
            }
        }
    }
    return moved;
}

/**
 * 1.x values not worth carrying over: the old default python path ("python"; 2.0
 * auto-detects) and the old default model (Google reroutes it from 1 Dec 2026).
 */
function isOldDefault(key: string, value: unknown): boolean {
    return (key === 'pythonPath' && value === 'python') || (key === 'model' && value === 'gemini-2.5-flash');
}
