// Runs `npm ci` in the current directory, unless node_modules came from this package-lock.json.
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { spawnSync } from 'node:child_process';

// The lockfile hash of the last successful install.
const LOCK_HASH_FILE = '.npm-ci-lock.sha256';

const lockHash = createHash('sha256').update(readFileSync('package-lock.json')).digest('hex');
const installedLockHash = existsSync(LOCK_HASH_FILE)
	? readFileSync(LOCK_HASH_FILE, 'utf8').trim()
	: '';

if (existsSync('node_modules') && installedLockHash === lockHash) {
	console.log(
		'[ui:bootstrap] Skipping npm ci because node_modules and package-lock marker are current.',
	);
} else {
	console.log(
		'[ui:bootstrap] Running npm ci because node_modules is missing or package-lock.json changed.',
	);
	const result = spawnSync('npm', ['ci'], { stdio: 'inherit' });
	if (result.error) {
		throw result.error;
	}
	if (result.status === 0) {
		writeFileSync(LOCK_HASH_FILE, `${lockHash}\n`, 'utf8');
	} else {
		console.error(`npm ci failed with exit code ${result.status ?? 1}`);
		process.exitCode = 1;
	}
}
