import { execFile, spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { WorkerPool } from "./workerPool.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
export const PROJECT_ROOT = path.resolve(__dirname, "..", "..", "..");

/** Python core entry: `python -m modules.vexlum worker` (JSONL over stdio). */
const WORKER_MODULE_FILE = path.join(PROJECT_ROOT, "modules", "vexlum", "__main__.py");
const DEFAULT_VENV = "~/.venvs/tf/bin/activate";
const DEFAULT_GPU_SHELL = "image-scoring-gpu-shell";
const DOCKER_START_TIMEOUT_MS = 60_000;

export interface WorkerLaunch {
    command: string;
    args: string[];
    mode: "custom" | "wsl" | "bash" | "gpu-shell";
    container?: string;
}

function windowsPathToWsl(winPath: string): string {
    const normalized = path.resolve(winPath).replace(/\\/g, "/");
    const match = /^([A-Za-z]):\/(.*)$/.exec(normalized);
    if (!match) return normalized;
    const drive = match[1].toLowerCase();
    return `/mnt/${drive}/${match[2]}`;
}

/** VEXLUM_<name>, falling back to the deprecated IS_BE_MCP_<name>. */
function envOpt(env: NodeJS.ProcessEnv, name: string): string | undefined {
    const v = env[`VEXLUM_${name}`]?.trim() || env[`IS_BE_MCP_${name}`]?.trim();
    return v || undefined;
}

/** How the Node host starts the Python vexlum worker. */
export function resolveWorkerLaunch(
    env: NodeJS.ProcessEnv = process.env,
    platform: NodeJS.Platform = process.platform,
): WorkerLaunch {
    const custom = envOpt(env, "WORKER_SHELL");
    if (custom) {
        return { command: "bash", args: ["-lc", custom], mode: "custom" };
    }

    const useWsl = platform === "win32" && envOpt(env, "USE_WSL") === "1";
    if (platform === "win32" && !useWsl) {
        const container = envOpt(env, "GPU_SHELL") || DEFAULT_GPU_SHELL;
        return {
            command: "docker",
            container,
            args: [
                "exec",
                "-i",
                "-w",
                "/app",
                "-e",
                "PYTHONPATH=/app",
                "-e",
                "ENABLE_MCP_SERVER=1",
                ...passthroughEnvArgs(env),
                container,
                "python",
                "-m",
                "modules.vexlum",
                "worker",
            ],
            mode: "gpu-shell",
        };
    }

    const venvActivate = envOpt(env, "VENV_ACTIVATE") || DEFAULT_VENV;
    const root = useWsl ? windowsPathToWsl(PROJECT_ROOT) : PROJECT_ROOT;
    const inner = `cd '${root.replace(/'/g, `'\\''`)}' && export ENABLE_MCP_SERVER=1 && export PYTHONPATH=. && source ${venvActivate} && python -m modules.vexlum worker`;

    if (useWsl) {
        return { command: "wsl", args: ["bash", "-lc", inner], mode: "wsl" };
    }
    return { command: "bash", args: ["-lc", inner], mode: "bash" };
}

/** Policy env the Python side reads; forwarded into gpu-shell so the host config controls it. */
const PASSTHROUGH_ENV = [
    "VEXLUM_ALLOW_ELEVATED",
    "VEXLUM_API_URL",
    "VEXLUM_LOCAL_ROOTS",
    "VEXLUM_MAX_RESPONSE_BYTES",
    "VEXLUM_TOKEN_SECRET",
    "MCP_PLAYWRIGHT_ENABLED",
];

function passthroughEnvArgs(env: NodeJS.ProcessEnv): string[] {
    const out: string[] = [];
    for (const name of PASSTHROUGH_ENV) {
        const v = env[name];
        if (v !== undefined && v !== "") {
            out.push("-e", `${name}=${v}`);
        }
    }
    return out;
}

let shellStart: Promise<void> | null = null;

/** `docker start` does nothing for a running container. Workers that start at the same time share one call. */
function ensureGpuShell(container: string): Promise<void> {
    shellStart ??= new Promise<void>((resolve, reject) => {
        execFile("docker", ["start", container], { windowsHide: true, timeout: DOCKER_START_TIMEOUT_MS }, (err) => {
            shellStart = null;
            if (!err) return resolve();
            reject(
                new Error(
                    `could not start ${container} for the MCP Python worker. Run: docker compose --profile gpu-shell up -d db gpu-shell`,
                ),
            );
        });
    });
    return shellStart;
}

async function startPythonWorker(): Promise<ChildProcessWithoutNullStreams> {
    const launch = resolveWorkerLaunch();
    // Only these two run the Python code of this folder. gpu-shell has its own, so a copy of dist is enough there.
    if ((launch.mode === "wsl" || launch.mode === "bash") && !fs.existsSync(WORKER_MODULE_FILE)) {
        throw new Error(`vexlum Python core not found: ${WORKER_MODULE_FILE}`);
    }
    if (launch.mode === "gpu-shell") {
        await ensureGpuShell(launch.container || DEFAULT_GPU_SHELL);
    }
    const proc = spawn(launch.command, launch.args, { stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
    await new Promise<void>((resolve, reject) => {
        proc.once("spawn", resolve);
        proc.once("error", reject);
    });
    return proc;
}

let maxWorkers = 1;
let startWorker = startPythonWorker;
let pool: WorkerPool | null = null;

/** Before the first call. One worker is enough for a single client; a shared server needs more. */
export function configurePythonWorkers(max: number, start = startPythonWorker): void {
    maxWorkers = max;
    startWorker = start;
    pool = null;
}

function getPool(): WorkerPool {
    pool ??= new WorkerPool(startWorker, maxWorkers);
    return pool;
}

export function invokePythonTool(
    tool: string,
    args: Record<string, unknown> = {},
    timeoutMs = 120_000,
): Promise<Record<string, unknown>> {
    return getPool().invoke(tool, args, timeoutMs);
}

/** Start the worker early (MCP server startup); it warms the catalog + tool stack itself. */
export function warmPythonWorker(): void {
    if (process.env.VEXLUM_WARM !== "0") getPool().warm();
}

export async function shutdownPythonWorkers(waitMs = 0): Promise<void> {
    const old = pool;
    pool = null;
    await old?.close(waitMs);
}

process.on("exit", () => void shutdownPythonWorkers());
