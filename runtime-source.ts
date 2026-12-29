import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

/** Hash packaged extension sources at module load, independent of the user's cwd. */
export function sourceDigest(root: string): string {
	const manifest = readFileSync(join(root, "package.json"));
	const paths: string[] = JSON.parse(manifest.toString()).files;
	const hash = createHash("sha256").update(manifest);
	for (const path of paths.filter(p => p.endsWith(".ts")).sort()) {
		const bytes = readFileSync(join(root, path));
		hash.update(`\0${path}\0${bytes.length}\0`).update(bytes);
	}
	return hash.digest("hex");
}

export const runtimeSource = (() => {
	try { return sourceDigest(fileURLToPath(new URL(".", import.meta.url))); }
	catch { return "unknown"; }
})();
