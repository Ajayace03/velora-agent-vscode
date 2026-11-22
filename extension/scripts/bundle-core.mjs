// Copies the Python core into the extension so it ships inside the .vsix:
//   ../core/src/velora        -> core/velora
//   ../core/requirements.lock -> core/requirements.lock
//   ../LICENSE                -> LICENSE
// The extension runs `python -m velora rpc` with PYTHONPATH=<extension>/core.
import { cpSync, existsSync, mkdirSync, rmSync } from 'node:fs';
import { dirname, join, basename } from 'node:path';
import { fileURLToPath } from 'node:url';

const extensionDir = join(dirname(fileURLToPath(import.meta.url)), '..');
const repoDir = join(extensionDir, '..');
const source = join(repoDir, 'core', 'src', 'velora');
const target = join(extensionDir, 'core');

if (!existsSync(source)) {
    console.error(`bundle-core: ${source} not found`);
    process.exit(1);
}

rmSync(target, { recursive: true, force: true });
mkdirSync(target, { recursive: true });
cpSync(source, join(target, 'velora'), {
    recursive: true,
    filter: path => basename(path) !== '__pycache__' && !path.endsWith('.pyc'),
});
cpSync(join(repoDir, 'core', 'requirements.lock'), join(target, 'requirements.lock'));
cpSync(join(repoDir, 'LICENSE'), join(extensionDir, 'LICENSE'));
console.log('bundle-core: copied the velora core into extension/core');
