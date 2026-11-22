import * as vscode from 'vscode';
import { ChildProcess, spawn } from 'child_process';

export interface ProcessResult {
    code: number | null;
    stdout: string;
    stderr: string;
}

export interface RunOptions {
    cwd?: string;
    env?: NodeJS.ProcessEnv;
    /** Receives every line of output as it arrives. */
    onLine?: (line: string, stream: 'stdout' | 'stderr') => void;
    token?: vscode.CancellationToken;
}

const MAX_CAPTURED_CHARS = 64 * 1024;

/** Stops a process and everything it started (pip, smoke-test scripts, ...). */
export function killProcessTree(child: ChildProcess): void {
    if (child.exitCode !== null || child.pid === undefined) {
        return;
    }
    if (process.platform === 'win32') {
        spawn('taskkill', ['/pid', String(child.pid), '/T', '/F'], { windowsHide: true });
    } else {
        child.kill('SIGTERM');
    }
}

/**
 * Runs a command without a shell and resolves with its exit code and (the tail of)
 * its output. Rejects only if the command cannot be started at all (e.g. ENOENT).
 */
export function runProcess(command: string, args: string[], options: RunOptions = {}): Promise<ProcessResult> {
    return new Promise((resolve, reject) => {
        let child: ChildProcess;
        try {
            child = spawn(command, args, { cwd: options.cwd, env: options.env, windowsHide: true });
        } catch (error) {
            reject(error);
            return;
        }

        const captured = { stdout: '', stderr: '' };
        const partial = { stdout: '', stderr: '' };

        const handle = (stream: 'stdout' | 'stderr') => (data: Buffer) => {
            const text = data.toString('utf8');
            captured[stream] = (captured[stream] + text).slice(-MAX_CAPTURED_CHARS);
            // Output arrives in arbitrary chunks; only hand complete lines to onLine.
            const lines = (partial[stream] + text).split(/\r?\n/);
            partial[stream] = lines.pop() ?? '';
            for (const line of lines) {
                options.onLine?.(line, stream);
            }
        };
        child.stdout?.on('data', handle('stdout'));
        child.stderr?.on('data', handle('stderr'));

        const cancellation = options.token?.onCancellationRequested(() => killProcessTree(child));

        child.on('error', error => {
            cancellation?.dispose();
            reject(error);
        });
        child.on('close', code => {
            cancellation?.dispose();
            for (const stream of ['stdout', 'stderr'] as const) {
                if (partial[stream]) {
                    options.onLine?.(partial[stream], stream);
                }
            }
            resolve({ code, stdout: captured.stdout, stderr: captured.stderr });
        });
    });
}

export function lastLine(text: string): string {
    const lines = text.trim().split(/\r?\n/);
    return lines[lines.length - 1] ?? '';
}
