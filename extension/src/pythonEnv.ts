import * as vscode from 'vscode';
import * as crypto from 'crypto';
import * as fs from 'fs';
import * as path from 'path';
import { lastLine, runProcess } from './process';
import { SECTION } from './settings';

// Oldest Python still receiving security updates (3.10 reached end of life in October 2026).
const MIN_PYTHON: [number, number] = [3, 11];
const MARKER_FILE = 'velora-requirements.sha256';

interface PythonCommand {
    command: string;
    args: string[];
    version: string;
}

function describe(python: { command: string; args: string[] }): string {
    return [python.command, ...python.args].join(' ');
}

/** Finds a Python 3.11+ interpreter: the configured path, or common commands. */
async function findBasePython(output: vscode.OutputChannel): Promise<PythonCommand> {
    const configured = (vscode.workspace.getConfiguration(SECTION).get<string>('pythonPath') ?? '').trim();
    const candidates = configured
        ? [{ command: configured, args: [] as string[] }]
        : process.platform === 'win32'
            ? [{ command: 'py', args: ['-3'] }, { command: 'python', args: [] }]
            : [{ command: 'python3', args: [] }, { command: 'python', args: [] }];

    const problems: string[] = [];
    for (const candidate of candidates) {
        try {
            const result = await runProcess(candidate.command,
                [...candidate.args, '-c', 'import sys; print("%d.%d" % sys.version_info[:2])']);
            const version = result.stdout.trim();
            const match = /^(\d+)\.(\d+)$/.exec(version);
            if (result.code !== 0 || !match) {
                problems.push(`${describe(candidate)}: ${lastLine(result.stderr) || 'did not run'}`);
                continue;
            }
            const [major, minor] = [Number(match[1]), Number(match[2])];
            if (major < MIN_PYTHON[0] || (major === MIN_PYTHON[0] && minor < MIN_PYTHON[1])) {
                problems.push(`${describe(candidate)} is Python ${version}`);
                continue;
            }
            output.appendLine(`>>> Using Python ${version} (${describe(candidate)})`);
            return { ...candidate, version };
        } catch (error) {
            problems.push(`${describe(candidate)}: not found`);
        }
    }

    const hint = configured
        ? `The configured Python path "${configured}" did not work.`
        : 'No Python installation was found.';
    output.appendLine(`>>> Python lookup failed: ${problems.join('; ')}`);
    throw new Error(`${hint} Install Python ${MIN_PYTHON.join('.')} or newer, or set ` +
        `"Velora: Python Path" in Settings.`);
}

/** Path of the Python inside Velora's environment (it may not exist yet). */
export function venvPythonPath(context: vscode.ExtensionContext): string {
    const venvPath = path.join(context.globalStorageUri.fsPath, 'venv');
    return process.platform === 'win32'
        ? path.join(venvPath, 'Scripts', 'python.exe')
        : path.join(venvPath, 'bin', 'python');
}

/** True when the environment exists and has the current lockfile installed (no I/O beyond reads). */
export function isPythonEnvironmentReady(context: vscode.ExtensionContext): boolean {
    try {
        const marker = path.join(context.globalStorageUri.fsPath, 'venv', MARKER_FILE);
        const requirements = fs.readFileSync(path.join(context.extensionPath, 'core', 'requirements.lock'), 'utf8');
        const wanted = crypto.createHash('sha256').update(requirements).digest('hex');
        return fs.existsSync(venvPythonPath(context)) && fs.readFileSync(marker, 'utf8').trim() === wanted;
    } catch {
        return false;
    }
}

/**
 * Creates (once) a virtual environment for the agent in the extension's global storage
 * and installs the core's hash-pinned requirements. Reinstalls only when the lockfile changes.
 * Returns the path to the environment's Python.
 */
export async function ensurePythonEnvironment(
    context: vscode.ExtensionContext,
    output: vscode.OutputChannel,
    progress: vscode.Progress<{ message?: string }>,
    token: vscode.CancellationToken,
): Promise<string> {
    const storage = context.globalStorageUri.fsPath;
    const venvPath = path.join(storage, 'venv');
    const venvPython = process.platform === 'win32'
        ? path.join(venvPath, 'Scripts', 'python.exe')
        : path.join(venvPath, 'bin', 'python');
    const requirementsPath = path.join(context.extensionPath, 'core', 'requirements.lock');
    const markerPath = path.join(venvPath, MARKER_FILE);

    const requirements = fs.readFileSync(requirementsPath, 'utf8');
    const wantedHash = crypto.createHash('sha256').update(requirements).digest('hex');

    const log = (line: string) => output.appendLine(`    ${line}`);

    if (!fs.existsSync(venvPython)) {
        progress.report({ message: 'Creating the Python environment (first run only)...' });
        const base = await findBasePython(output);
        fs.rmSync(venvPath, { recursive: true, force: true }); // Clear any half-created env.
        fs.mkdirSync(storage, { recursive: true });
        const result = await runProcess(base.command, [...base.args, '-m', 'venv', venvPath],
            { onLine: log, token });
        if (token.isCancellationRequested) {
            throw new vscode.CancellationError();
        }
        if (result.code !== 0 || !fs.existsSync(venvPython)) {
            throw new Error(`Could not create a Python virtual environment with ${describe(base)}: ` +
                `${lastLine(result.stderr) || `exit code ${result.code}`}. ` +
                'On Debian/Ubuntu, install the python3-venv package.');
        }
    }

    const installedHash = fs.existsSync(markerPath) ? fs.readFileSync(markerPath, 'utf8').trim() : '';
    if (installedHash !== wantedHash) {
        progress.report({ message: 'Installing the agent\'s Python packages...' });
        output.appendLine('>>> Installing Python packages for the agent...');
        const result = await runProcess(venvPython,
            ['-m', 'pip', 'install', '--disable-pip-version-check', '--require-hashes', '-r', requirementsPath],
            { onLine: log, token });
        if (token.isCancellationRequested) {
            throw new vscode.CancellationError();
        }
        if (result.code !== 0) {
            throw new Error(`Installing the agent's Python packages failed: ` +
                `${lastLine(result.stderr) || `exit code ${result.code}`}. Check your internet connection.`);
        }
        fs.writeFileSync(markerPath, wantedHash, 'utf8');
    }

    return venvPython;
}
