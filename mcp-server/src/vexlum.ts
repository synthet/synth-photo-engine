#!/usr/bin/env node
/**
 * vexlum — single entry point for Vexlum Scoring (image-scoring-pipeline).
 *
 *   node dist/vexlum.js            stdio MCP server: search, resolve, execute (HTTP behind a gateway: sharedHttpServer.ts)
 *   node dist/vexlum.js search ... CLI (same worker, browser.* included)
 *
 * The Python core (modules/vexlum) runs in image-scoring-gpu-shell; this host adds the
 * Playwright child for browser.* actions. Contract: docs/technical/VEXLUM_MCP.md
 */
import os from "node:os";
import path from "node:path";

import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";

import { CliUsageError, formatResult, parseCliArgs, USAGE } from "./cli.js";
import { callVexlumTool, createVexlumServer, VEXLUM_VERSION } from "./createVexlumServer.js";
import { SHARED_VEXLUM, VEXLUM } from "./names.js";
import { readSharedHttpSettings, startSharedHttpServer } from "./sharedHttpServer.js";
import { shutdownPlaywrightClient } from "./utils/playwrightBridge.js";
import { configurePythonWorkers, shutdownPythonWorkers, warmPythonWorker } from "./utils/pythonBridge.js";

/** So many slow calls can run at the same time before another client has to wait. */
const SHARED_WORKERS = 4;
const STOP_WAIT_MS = 2_000;

/** A gateway stops this process with a signal. Its workers run in a container and have to be told. */
function stopOnSignal(): void {
    let stopping = false;
    const stop = async () => {
        if (stopping) return;
        stopping = true;
        const limit = new Promise((resolve) => setTimeout(resolve, STOP_WAIT_MS));
        await Promise.race([Promise.allSettled([shutdownPythonWorkers(STOP_WAIT_MS), shutdownPlaywrightClient()]), limit]);
        process.exit(0);
    };
    for (const signal of ["SIGINT", "SIGTERM", "SIGBREAK"] as const) process.on(signal, () => void stop());
}

export async function runMcpServer(serverName: string = VEXLUM): Promise<void> {
    const http = readSharedHttpSettings();
    if (http) {
        // No worker is started here: many clients connect and never call a tool.
        configurePythonWorkers(SHARED_WORKERS);
        // The browser names its files relative to its start folder, which no client knows here.
        process.env.PLAYWRIGHT_MCP_OUTPUT_DIR ??= path.join(os.tmpdir(), SHARED_VEXLUM);
        stopOnSignal();
        await startSharedHttpServer(http, () => createVexlumServer(SHARED_VEXLUM).server);
        console.error(`${SHARED_VEXLUM} MCP v${VEXLUM_VERSION} on port ${http.port}`);
        return;
    }
    const { server, toolDefs } = createVexlumServer(serverName);
    const transport = new StdioServerTransport();
    await server.connect(transport);
    warmPythonWorker();
    console.error(`${serverName} MCP v${VEXLUM_VERSION} — tools: ${toolDefs.map((t) => t.name).join(", ")}`);
}

async function runCli(argv: string[]): Promise<number> {
    let cmd;
    try {
        cmd = parseCliArgs(argv);
    } catch (err) {
        if (err instanceof CliUsageError) {
            process.stderr.write(`vexlum: ${err.message}\n\n${USAGE}`);
            return 2;
        }
        throw err;
    }
    if (cmd.command === "help") {
        process.stdout.write(USAGE);
        return 0;
    }
    if (cmd.command === "version") {
        process.stdout.write(`${VEXLUM_VERSION}\n`);
        return 0;
    }
    if (cmd.command === "mcp") {
        await runMcpServer();
        return -1; // keep running
    }
    try {
        const result = await callVexlumTool(cmd.tool ?? "", cmd.args);
        process.stdout.write(formatResult(cmd, result) + "\n");
        return result.status === "error" ? 1 : 0;
    } finally {
        void shutdownPythonWorkers();
        await shutdownPlaywrightClient().catch(() => undefined);
    }
}

const isMain = process.argv[1] && /vexlum(\.js)?$/.test(process.argv[1].replace(/\\/g, "/"));
if (isMain) {
    runCli(process.argv.slice(2))
        .then((code) => {
            if (code >= 0) process.exit(code);
        })
        .catch((error) => {
            console.error("vexlum fatal error:", error);
            process.exit(1);
        });
}
