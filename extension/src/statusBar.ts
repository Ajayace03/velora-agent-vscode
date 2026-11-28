import * as vscode from 'vscode';
import { ApplyResult, describeVerification } from './agentRunner';
import { SECTION } from './settings';

const IDLE_TEXT = '$(wand) Velora';
const IDLE_TOOLTIP = 'Velora: restructure, document and verify this Python project. Click to open the panel.';

/** One status bar item: what Velora is doing, or how the last run went. Click opens the panel. */
export class StatusBar implements vscode.Disposable {
    private readonly item: vscode.StatusBarItem;
    private readonly listener: vscode.Disposable;
    private text = IDLE_TEXT;
    private tooltip = IDLE_TOOLTIP;

    constructor() {
        this.item = vscode.window.createStatusBarItem('velora.status', vscode.StatusBarAlignment.Left, 50);
        this.item.name = 'Velora';
        this.item.command = 'velora.start';
        this.render();
        this.listener = vscode.workspace.onDidChangeConfiguration(event => {
            if (event.affectsConfiguration(`${SECTION}.statusBar`)) {
                this.render();
            }
        });
    }

    /** While a step runs: a spinner and its title. */
    busy(title: string) {
        this.item.text = `$(sync~spin) ${title}…`;
        this.item.tooltip = title;
        this.show();
    }

    /** Back to the last result. */
    idle() {
        this.render();
    }

    /** After a restructure: the health change, the verification and the tokens used. */
    showRun(r: ApplyResult) {
        const failed = r.verification?.passed === false;
        const score = r.health ? ` ${r.health.before}→${r.health.after}` : '';
        const tokens = r.offline ? 'offline, no AI used' : `${r.usage.totalTokens} tokens in ${r.usage.calls} AI call(s)`;
        const where = r.mode === 'git' ? `branch ${r.branch}` : 'structured_project/';
        this.showText(failed ? `$(warning) Velora:${score}` : `$(check) Velora:${score}`,
            `Last run: restructured into ${where}.\n${describeVerification(r.verification)}\n${tokens}.\nClick to open the panel.`);
    }

    showText(text: string, tooltip: string) {
        this.text = text;
        this.tooltip = tooltip;
        this.render();
    }

    get current(): { text: string; tooltip: string } {
        return { text: this.text, tooltip: this.tooltip };
    }

    private render() {
        this.item.text = this.text;
        this.item.tooltip = this.tooltip;
        this.show();
    }

    private show() {
        if (vscode.workspace.getConfiguration(SECTION).get<boolean>('statusBar') ?? true) {
            this.item.show();
        } else {
            this.item.hide();
        }
    }

    dispose() {
        this.listener.dispose();
        this.item.dispose();
    }
}
