import { defineConfig } from '@vscode/test-cli';

// Two test targets:
//   npx vscode-test --label stable    latest VS Code
//   npx vscode-test --label minimum   the oldest version Velora supports (engines.vscode),
//                                     which also covers editors built on older VS Code
//                                     bases such as Cursor and Windsurf.
export default defineConfig([
	{ label: 'stable', files: 'out/test/**/*.test.js', version: 'stable' },
	{ label: 'minimum', files: 'out/test/**/*.test.js', version: '1.85.0' },
]);
