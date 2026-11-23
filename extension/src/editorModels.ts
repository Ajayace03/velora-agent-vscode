import * as vscode from 'vscode';
import { SECTION } from './settings';

/**
 * The editor's own language models (VS Code's `vscode.lm`, e.g. GitHub Copilot), used
 * when `velora.provider` is `editor`. The core asks for a completion with an
 * `llm/complete` request; the answer goes back as plain text (the core validates it).
 *
 * `vscode.lm` is newer than Velora's minimum VS Code version and missing in some
 * forks (Cursor, Windsurf), so it is feature-detected, never assumed.
 */

interface ChatModel {
    id: string;
    name?: string;
    family?: string;
    countTokens?(text: string, token?: vscode.CancellationToken): Thenable<number>;
    sendRequest(messages: unknown[], options: unknown, token?: vscode.CancellationToken): Thenable<{ text: AsyncIterable<string> }>;
}

interface LanguageModelApi {
    selectChatModels(selector?: Record<string, string>): Thenable<ChatModel[]>;
}

function lmApi(): LanguageModelApi | undefined {
    const lm = (vscode as unknown as { lm?: Partial<LanguageModelApi> }).lm;
    return typeof lm?.selectChatModels === 'function' ? lm as LanguageModelApi : undefined;
}

/** True when this editor offers its language models to extensions. */
export function editorModelsAvailable(): boolean {
    return lmApi() !== undefined;
}

async function pickModel(api: LanguageModelApi, wanted: string): Promise<ChatModel | undefined> {
    if (wanted) {
        const byFamily = await api.selectChatModels({ family: wanted });
        if (byFamily.length) {
            return byFamily[0];
        }
        const all = await api.selectChatModels({});
        return all.find(m => m.id === wanted || m.name === wanted);
    }
    return (await api.selectChatModels({}))[0];
}

async function count(model: ChatModel, text: string, token: vscode.CancellationToken): Promise<number> {
    try {
        return model.countTokens ? await model.countTokens(text, token) : Math.ceil(text.length / 4);
    } catch {
        return Math.ceil(text.length / 4);
    }
}

export interface EditorCompletion {
    text: string;
    model: string;
    inputTokens: number;
    outputTokens: number;
}

/** Runs one prompt on the editor's model. Throws an Error with a user-facing message. */
export async function completeWithEditorModel(prompt: string, token: vscode.CancellationToken): Promise<EditorCompletion> {
    const api = lmApi();
    if (!api) {
        throw new Error('This editor does not offer its AI models to extensions. Set "Velora: Provider" to gemini, '
            + 'openaiCompatible or offline.');
    }
    const wanted = (vscode.workspace.getConfiguration(SECTION).get<string>('editorModel') ?? '').trim();
    const model = await pickModel(api, wanted);
    if (!model) {
        throw new Error(wanted
            ? `No editor model matches "${wanted}" (velora.editorModel). Leave it empty to use the first available model.`
            : 'No editor language model is available. Sign in to GitHub Copilot (or another model provider) first.');
    }
    const message = (vscode as unknown as { LanguageModelChatMessage: { User(text: string): unknown } })
        .LanguageModelChatMessage.User(prompt);
    let text = '';
    try {
        const response = await model.sendRequest([message], {
            justification: 'Velora uses the model to choose folder names and write short README text for your project.',
        }, token);
        for await (const part of response.text) {
            text += part;
        }
    } catch (error) {
        const detail = error instanceof Error ? error.message : String(error);
        throw new Error(`The editor's model (${model.name ?? model.id}) could not answer: ${detail}`);
    }
    return {
        text,
        model: model.name ?? model.id,
        inputTokens: await count(model, prompt, token),
        outputTokens: await count(model, text, token),
    };
}
