import * as vscode from 'vscode';
import * as fs from 'fs';
import * as os from 'os';
import * as path from 'path';
import { ensurePythonEnvironment, isPythonEnvironmentReady, venvPythonPath } from './pythonEnv';

/**
 * Makes Velora's MCP server (`python -m velora mcp`) available to the editor's AI agent.
 *
 * - VS Code: an MCP server definition provider (`vscode.lm.registerMcpServerDefinitionProvider`).
 * - Cursor: `vscode.cursor.mcp.registerServer`; because some Cursor versions don't list
 *   extension-registered servers, the setup command can also add Velora to ~/.cursor/mcp.json.
 * - Windsurf: the setup command can add Velora to ~/.codeium/windsurf/mcp_config.json.
 * - Other editors: the setup command shows the mcp.json entry to add by hand.
 *
 * Both APIs are newer than Velora's minimum VS Code version, so they are detected at
 * runtime. The server is only advertised once its Python environment is installed:
 * definitions must be ready to run without asking anything (VS Code's guidance), so
 * installing happens in the explicit "Velora: Set Up MCP Server" command.
 */

export const MCP_PROVIDER_ID = 'velora';
const SERVER_NAME = 'velora';

interface ServerCommand {
    command: string;
    args: string[];
    env: Record<string, string>;
}

type LmWithMcp = {
    registerMcpServerDefinitionProvider?(id: string, provider: unknown): vscode.Disposable;
};
type McpStdioCtor = new (label: string, command: string, args?: string[], env?: Record<string, string>,
    version?: string) => unknown;
type CursorMcp = {
    registerServer?(config: { name: string; server: ServerCommand }): void;
    unregisterServer?(name: string): void;
};

function vscodeMcp(): { lm: Required<LmWithMcp>; Definition: McpStdioCtor } | undefined {
    const api = vscode as unknown as { lm?: LmWithMcp; McpStdioServerDefinition?: McpStdioCtor };
    if (typeof api.lm?.registerMcpServerDefinitionProvider === 'function' && api.McpStdioServerDefinition) {
        return { lm: api.lm as Required<LmWithMcp>, Definition: api.McpStdioServerDefinition };
    }
    return undefined;
}

function cursorMcp(): Required<CursorMcp> | undefined {
    const mcp = (vscode as unknown as { cursor?: { mcp?: CursorMcp } }).cursor?.mcp;
    return typeof mcp?.registerServer === 'function'
        ? { registerServer: mcp.registerServer.bind(mcp), unregisterServer: (mcp.unregisterServer ?? (() => undefined)).bind(mcp) }
        : undefined;
}

/** How the editor starts the server (stdio). */
export function serverCommand(context: vscode.ExtensionContext): ServerCommand {
    return {
        command: venvPythonPath(context),
        args: ['-m', 'velora', 'mcp'],
        env: { PYTHONPATH: path.join(context.extensionPath, 'core'), PYTHONIOENCODING: 'utf-8' },
    };
}

/** The MCP config file of a VS Code-based editor that reads one (by its app name), if known. */
export function editorMcpConfigFile(appName: string = vscode.env.appName, home: string = os.homedir()): string | undefined {
    const app = appName.toLowerCase();
    if (app.includes('cursor')) {
        return path.join(home, '.cursor', 'mcp.json');
    }
    if (app.includes('windsurf')) {
        return path.join(home, '.codeium', 'windsurf', 'mcp_config.json');
    }
    return undefined;
}

/**
 * Adds (or updates) Velora's entry under "mcpServers" in an editor's MCP config file, keeping
 * every other server. An existing file is backed up first. Throws if the file is not valid
 * JSON, so a hand-edited config is never overwritten.
 */
export function addToMcpConfig(file: string, server: ServerCommand): 'added' | 'updated' | 'unchanged' {
    let config: Record<string, unknown> = {};
    if (fs.existsSync(file)) {
        const text = fs.readFileSync(file, 'utf8');
        try {
            config = text.trim() ? JSON.parse(text) : {};
        } catch {
            throw new Error(`${file} is not valid JSON, so Velora did not change it. Add the "velora" entry by hand.`);
        }
        if (typeof config !== 'object' || config === null || Array.isArray(config)) {
            throw new Error(`${file} does not contain a JSON object, so Velora did not change it.`);
        }
    }
    const servers = (typeof config.mcpServers === 'object' && config.mcpServers !== null
        ? config.mcpServers : {}) as Record<string, unknown>;
    const before = JSON.stringify(servers[SERVER_NAME]);
    if (before === JSON.stringify(server)) {
        return 'unchanged';
    }
    fs.mkdirSync(path.dirname(file), { recursive: true });
    if (fs.existsSync(file)) {
        fs.copyFileSync(file, `${file}.velora-backup`);
    }
    config.mcpServers = { ...servers, [SERVER_NAME]: server };
    fs.writeFileSync(file, JSON.stringify(config, null, 2) + '\n', 'utf8');
    return before === undefined ? 'added' : 'updated';
}

/** The mcp.json entries for editors without a registration API. */
export function manualConfig(context: vscode.ExtensionContext): string {
    const server = serverCommand(context);
    const vscodeStyle = { servers: { [SERVER_NAME]: { type: 'stdio', ...server } } };
    const cursorStyle = { mcpServers: { [SERVER_NAME]: server } };
    return [
        '// Velora MCP server. Add one of these to your editor\'s MCP configuration.',
        '// VS Code style (.vscode/mcp.json or the user mcp.json):',
        JSON.stringify(vscodeStyle, null, 2),
        '',
        '// Cursor / Windsurf / Claude Desktop style (mcpServers):',
        JSON.stringify(cursorStyle, null, 2),
        '',
    ].join('\n');
}

export class McpRegistration implements vscode.Disposable {
    private readonly changed = new vscode.EventEmitter<void>();
    private readonly disposables: vscode.Disposable[] = [this.changed];
    private cursorRegistered = false;

    constructor(private readonly context: vscode.ExtensionContext, private readonly log: (line: string) => void = () => undefined) {
        const api = vscodeMcp();
        if (api) {
            this.disposables.push(api.lm.registerMcpServerDefinitionProvider(MCP_PROVIDER_ID, {
                onDidChangeMcpServerDefinitions: this.changed.event,
                provideMcpServerDefinitions: () => this.definitions(api.Definition),
                resolveMcpServerDefinition: (definition: unknown) => definition,
            }));
        }
        this.registerWithCursor();
    }

    /** Which registration this editor supports. */
    static support(): 'vscode' | 'cursor' | 'manual' {
        return vscodeMcp() ? 'vscode' : cursorMcp() ? 'cursor' : 'manual';
    }

    private definitions(Definition: McpStdioCtor): unknown[] {
        if (!isPythonEnvironmentReady(this.context)) {
            return [];   // not installed yet: "Velora: Set Up MCP Server" installs it, then this fires again
        }
        const server = serverCommand(this.context);
        const version = String(this.context.extension.packageJSON.version ?? '');
        return [new Definition('Velora', server.command, server.args, server.env, version)];
    }

    private registerWithCursor(): void {
        const cursor = cursorMcp();
        if (!cursor || this.cursorRegistered || !isPythonEnvironmentReady(this.context)) {
            return;
        }
        try {
            cursor.registerServer({ name: SERVER_NAME, server: serverCommand(this.context) });
            this.cursorRegistered = true;
            this.log('>>> MCP: registered the "velora" server with Cursor (Cursor Settings > MCP).');
        } catch (error) {
            this.log(`>>> MCP: Cursor did not accept the registration: ${error instanceof Error ? error.message : String(error)}`);
        }
    }

    /** Called after the Python environment was (re)installed. */
    refresh(): void {
        this.changed.fire();
        this.registerWithCursor();
    }

    dispose(): void {
        if (this.cursorRegistered) {
            cursorMcp()?.unregisterServer(SERVER_NAME);
        }
        this.disposables.forEach(d => d.dispose());
    }
}

/** "Velora: Set Up MCP Server": installs the environment, then registers or shows the config. */
export async function setUpMcpServer(context: vscode.ExtensionContext, output: vscode.OutputChannel,
    registration: McpRegistration): Promise<void> {
    try {
        await vscode.window.withProgress(
            { location: vscode.ProgressLocation.Notification, title: 'Velora: setting up the MCP server', cancellable: true },
            (progress, token) => ensurePythonEnvironment(context, output, progress, token));
    } catch (error) {
        if (!(error instanceof vscode.CancellationError)) {
            vscode.window.showErrorMessage(`Velora: ${error instanceof Error ? error.message : String(error)}`);
        }
        return;
    }
    registration.refresh();
    const support = McpRegistration.support();
    const configFile = editorMcpConfigFile();
    if (configFile) {
        // Cursor and Windsurf: their agent reads its own config file, which always works.
        const app = vscode.env.appName;
        const note = support === 'cursor' || support === 'vscode'
            ? `Velora registered its MCP server with ${app}. If the agent doesn't list "velora" (Settings > MCP), add it to ${app}'s MCP config.`
            : `${app} reads MCP servers from ${configFile}.`;
        const choice = await vscode.window.showInformationMessage(note, 'Add to MCP config', 'Show entry');
        if (choice === 'Add to MCP config') {
            try {
                const outcome = addToMcpConfig(configFile, serverCommand(context));
                output.appendLine(`>>> MCP: ${outcome} "velora" in ${configFile}`);
                vscode.window.showInformationMessage(outcome === 'unchanged'
                    ? `Velora is already in ${configFile}.`
                    : `Added Velora to ${configFile}. Turn "velora" on in ${app}'s MCP settings if it is off, or restart ${app}.`);
            } catch (error) {
                vscode.window.showErrorMessage(`Velora: ${error instanceof Error ? error.message : String(error)}`);
            }
        } else if (choice === 'Show entry') {
            const document = await vscode.workspace.openTextDocument({ language: 'jsonc', content: manualConfig(context) });
            await vscode.window.showTextDocument(document);
        }
        return;
    }
    if (support !== 'manual') {
        vscode.window.showInformationMessage(
            'Velora\'s MCP server is available to your editor\'s agent as "velora". Ask the agent to restructure '
            + 'your project with Velora; its own model does the planning, so Velora uses no tokens.');
        return;
    }
    const document = await vscode.workspace.openTextDocument({ language: 'jsonc', content: manualConfig(context) });
    await vscode.window.showTextDocument(document);
    vscode.window.showInformationMessage(
        'This editor has no API for registering MCP servers. Add the "velora" entry shown to its MCP configuration.');
}
