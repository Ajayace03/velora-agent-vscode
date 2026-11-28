import { defineConfig } from '@vscode/test-cli';

// Two test targets:
//   npx vscode-test --label stable    latest VS Code
//   npx vscode-test --label minimum   the oldest version Velora supports (engines.vscode),
//                                     which also covers editors built on older VS Code
//                                     bases such as Cursor and Windsurf.
//
// macOS limits socket paths to about 103 characters, and VS Code puts its main socket in the
// user-data folder: under extension/.vscode-test/ in a CI checkout that is too long, and
// VS Code fails to start ("listen EINVAL"). On macOS the tests use a short folder in /tmp.
const launchArgs = label => (process.platform === 'darwin' ? [`--user-data-dir=/tmp/velora-vscode-${label}`] : []);

export default defineConfig([
	{ label: 'stable', files: 'out/test/**/*.test.js', version: 'stable', launchArgs: launchArgs('stable') },
	{ label: 'minimum', files: 'out/test/**/*.test.js', version: '1.85.0', launchArgs: launchArgs('minimum') },
]);
