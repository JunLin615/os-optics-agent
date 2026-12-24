/**
 * OS Optics: the temporary folder of a read-only PowerShell command on Windows. The build copies this file beside the
 * sandbox runner of the packaged runtime and the overlay (packaging/identity/overlay.json) makes the runner call it.
 * The desktop app gets the same from os-optics-harness, desktop/patches/0029; keep the two alike.
 *
 * PowerShell asks the system's script policy with two files it writes to temp at startup. A read-only command cannot
 * write there, so it fell back to ConstrainedLanguage: the executor's UTF-8 preamble failed (two error records before
 * every command), cmdlets printed in the console's code page, and .NET calls were refused. The runner starts such a
 * command with its own empty folder as temp, where the command may create files and nothing else, and removes it after
 * the command. The command itself begins by taking the ambient temp back: in a temp that takes files but no folders, a
 * program can look for a free folder name for ever (Python's `tempfile.mkdtemp` on Windows).
 */
import { mkdtempSync, rmSync } from "node:fs";
import { join, win32 as windowsPath } from "node:path";
import {
	buildExplicitAccess, buildLowLabelAcl, findLogonSid, makeWellKnownSid, mergeAndApply, openCurrentProcessToken,
	readCurrentSecurity,
} from "./types-DXWX0PXB.js";

const GRANT_ACCESS = 1;
const FILE_ADD_FILE = 0x0002;
const WIN_LOW_LABEL_SID = 66;

/** The ambient temp while PowerShell starts. */
const AMBIENT = { TMP: "OSO_AMBIENT_TMP", TEMP: "OSO_AMBIENT_TEMP" };
const RESTORE = `$env:TMP = $env:${AMBIENT.TMP}; $env:TEMP = $env:${AMBIENT.TEMP}; $env:${AMBIENT.TMP} = $null; $env:${AMBIENT.TEMP} = $null; `;

/** The arguments of a `-Command <text>` that first takes the ambient temp back; undefined for any other form. */
function restoringTemp(args) {
	const text = args.at(-1);
	if (text === undefined || text === "-" || args.at(-2)?.toLowerCase() !== "-command") return undefined;
	return [...args.slice(0, -1), RESTORE + text];
}

/** Keep the ambient temp for `RESTORE` in this process's environment, which the command inherits. */
function keepAmbientTemp(api) {
	return ["TMP", "TEMP"].every((name) => {
		const value = process.env[name];
		return value === undefined || api.setEnvironmentVariableW(AMBIENT[name], value) !== 0;
	});
}

/** Let `sidPtr` create files in the new folder `path`, and nothing more: no inheritance, no subfolders, no deletes
 * through the folder. The Low label lets the Low-integrity command use it. */
function grantFileCreation(api, path, sidPtr, lowLabelSidPtr) {
	const label = buildLowLabelAcl(api, lowLabelSidPtr);
	let current;
	try {
		current = readCurrentSecurity(api, path);
	} catch (error) {
		api.localFree(label);
		throw error;
	}
	mergeAndApply(api, path, buildExplicitAccess(sidPtr, GRANT_ACCESS, FILE_ADD_FILE, 0), current.oldAcl,
		{ kind: "apply", acl: label }, current.descriptor, "grantFileCreation");
}

/** Create the folder under `root`; undefined, with nothing left behind, when it could not be prepared. */
function createProbeDir(api, root) {
	let directory;
	let token;
	try {
		directory = mkdtempSync(join(root, "dsh-ps-"));
		token = openCurrentProcessToken(api);
		// The two small SID copies live as long as the runner: one command.
		grantFileCreation(api, directory, findLogonSid(api, token), makeWellKnownSid(api, WIN_LOW_LABEL_SID));
		return directory;
	} catch {
		if (directory !== undefined) rmSync(directory, { recursive: true, force: true });
		return undefined;
	} finally {
		if (token !== undefined) api.closeHandle(token);
	}
}

/**
 * The folder and the arguments a read-only command starts with.
 * @returns undefined for another program than PowerShell, or when the folder could not be prepared: the command then
 * runs as the published runner runs it.
 */
export function probeStart(api, { command, args, temp }) {
	if (!/^(?:powershell|pwsh)(?:\.exe)?$/i.test(windowsPath.basename(command))) return undefined;
	const restoring = restoringTemp(args);
	if (restoring === undefined || !keepAmbientTemp(api)) return undefined;
	const directory = createProbeDir(api, temp);
	return directory === undefined ? undefined : { directory, args: restoring };
}
