import * as vscode from 'vscode';
import { ChildProcess, spawn } from 'child_process';
import { killProcessTree } from './process';

/** Error returned by the core for a request (JSON-RPC error object). */
export class CoreError extends Error {
    constructor(message: string, readonly code: number, readonly data?: { phase?: number; exitCode?: number }) {
        super(message);
    }
}

type Pending = { resolve: (value: unknown) => void; reject: (reason: unknown) => void };
type NotificationHandler = (method: string, params: Record<string, unknown>) => void;
/** Answers a request the core sends to the extension (e.g. `llm/complete`). */
type RequestHandler = (method: string, params: Record<string, unknown>) => Promise<unknown>;

export interface CoreClientOptions {
    pythonPath: string;
    /** Folder containing the `velora` package (added to PYTHONPATH). */
    corePath: string;
    cwd: string;
    env?: NodeJS.ProcessEnv;
    onNotification?: NotificationHandler;
    onRequest?: RequestHandler;
    /** Lines the core writes to stderr (warnings, tracebacks). */
    onStderr?: (line: string) => void;
}

/**
 * Client for the velora core's JSON-RPC 2.0 server (`python -m velora rpc`):
 * one JSON message per line over the child process's stdin/stdout.
 */
export class CoreClient implements vscode.Disposable {
    private readonly child: ChildProcess;
    private readonly pending = new Map<number, Pending>();
    private nextId = 1;
    private stdoutBuffer = '';
    private stderrBuffer = '';
    private lastStderrLine = '';
    private exited = false;

    constructor(private readonly options: CoreClientOptions) {
        this.child = spawn(options.pythonPath, ['-m', 'velora', 'rpc'], {
            cwd: options.cwd,
            env: {
                ...process.env,
                ...options.env,
                PYTHONPATH: options.corePath,
                PYTHONIOENCODING: 'utf-8',
                PYTHONUNBUFFERED: '1',
            },
            windowsHide: true,
        });
        this.child.stdout?.on('data', (data: Buffer) => this.onStdout(data.toString('utf8')));
        this.child.stderr?.on('data', (data: Buffer) => this.onStderr(data.toString('utf8')));
        this.child.on('error', error => this.failAll(new Error(`Could not start the Velora core: ${error.message}`)));
        // Writing to a core that has just stopped (cancelled, crashed) raises EPIPE on the pipe;
        // unhandled, that error would take down the extension host. The 'close' handler reports it.
        this.child.stdin?.on('error', () => { this.exited = true; });
        this.child.on('close', code => {
            this.exited = true;
            if (this.stderrBuffer) {
                this.options.onStderr?.(this.stderrBuffer);
            }
            const detail = this.lastStderrLine ? `: ${this.lastStderrLine}` : '';
            this.failAll(new Error(`The Velora core stopped (exit code ${code})${detail}`));
        });
    }

    /** Sends a request; cancelling the token stops the core process. */
    request<T>(method: string, params: Record<string, unknown> = {}, token?: vscode.CancellationToken): Promise<T> {
        if (this.exited) {
            return Promise.reject(new Error('The Velora core is not running.'));
        }
        const id = this.nextId++;
        return new Promise<T>((resolve, reject) => {
            const cancellation = token?.onCancellationRequested(() => {
                this.pending.delete(id);
                reject(new vscode.CancellationError());
                this.dispose();
            });
            this.pending.set(id, {
                resolve: value => { cancellation?.dispose(); resolve(value as T); },
                reject: reason => { cancellation?.dispose(); reject(reason); },
            });
            this.send({ jsonrpc: '2.0', id, method, params });
        });
    }

    dispose(): void {
        if (!this.exited) {
            this.exited = true;          // stopping: no more writes, new requests are refused
            killProcessTree(this.child);
        }
    }

    private send(message: unknown): void {
        const stdin = this.child.stdin;
        if (this.exited || !stdin || stdin.destroyed || !stdin.writable) {
            return;
        }
        stdin.write(JSON.stringify(message) + '\n');
    }

    private onStdout(text: string): void {
        const lines = (this.stdoutBuffer + text).split(/\r?\n/);
        this.stdoutBuffer = lines.pop() ?? '';
        for (const line of lines) {
            if (line.trim()) {
                this.handleMessage(line);
            }
        }
    }

    private onStderr(text: string): void {
        const lines = (this.stderrBuffer + text).split(/\r?\n/);
        this.stderrBuffer = lines.pop() ?? '';
        for (const line of lines) {
            if (line.trim()) {
                this.lastStderrLine = line.trim();
            }
            this.options.onStderr?.(line);
        }
    }

    private handleMessage(line: string): void {
        let message: { id?: number | string | null; method?: string; params?: Record<string, unknown>;
            result?: unknown; error?: { code: number; message: string; data?: CoreError['data'] } };
        try {
            message = JSON.parse(line);
        } catch {
            this.options.onStderr?.(`[core] unexpected output: ${line}`);
            return;
        }
        if (message.method && message.id === undefined) {
            this.options.onNotification?.(message.method, message.params ?? {});
            return;
        }
        if (message.method && message.id !== undefined && message.id !== null) {
            void this.answer(message.id, message.method, message.params ?? {});
            return;
        }
        const pending = typeof message.id === 'number' ? this.pending.get(message.id) : undefined;
        if (!pending) {
            return;
        }
        this.pending.delete(message.id as number);
        if (message.error) {
            pending.reject(new CoreError(message.error.message, message.error.code, message.error.data));
        } else {
            pending.resolve(message.result);
        }
    }

    private async answer(id: number | string, method: string, params: Record<string, unknown>): Promise<void> {
        let reply: Record<string, unknown>;
        try {
            if (!this.options.onRequest) {
                throw Object.assign(new Error(`Method not found: ${method}`), { code: -32601 });
            }
            reply = { jsonrpc: '2.0', id, result: await this.options.onRequest(method, params) };
        } catch (error) {
            const code = typeof (error as { code?: unknown }).code === 'number' ? (error as { code: number }).code : -32000;
            reply = { jsonrpc: '2.0', id, error: { code, message: error instanceof Error ? error.message : String(error) } };
        }
        this.send(reply);
    }

    private failAll(error: Error): void {
        for (const pending of this.pending.values()) {
            pending.reject(error);
        }
        this.pending.clear();
    }
}
