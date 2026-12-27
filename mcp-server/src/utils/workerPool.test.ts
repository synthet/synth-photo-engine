import assert from "node:assert/strict";
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { once } from "node:events";
import { afterEach, describe, it } from "node:test";

import { WorkerPool } from "./workerPool.js";

/** Answers one line at a time, like modules/vexlum/worker.py. */
const FAKE_WORKER = `
const lines = require("node:readline").createInterface({ input: process.stdin });
(async () => {
    for await (const line of lines) {
        if (line === "__shutdown__") break;
        const { id, tool, args } = JSON.parse(line);
        if (tool === "die") process.exit(3);
        if (tool === "garbage") { console.log("NaN?"); continue; }
        if (tool === "noId") { console.log(args.line ?? "{}"); continue; }
        if (tool === "hang") await new Promise(() => setInterval(() => {}, 1_000));
        if (tool === "noise") { console.log("noise"); await new Promise((r) => setTimeout(r, args.ms)); }
        if (tool === "sleep") await new Promise((r) => setTimeout(r, args.ms));
        console.log(JSON.stringify({ status: "success", tool, pid: process.pid, n: args.n, _request_id: id }));
    }
    process.exit(0);
})();
`;

let started: ChildProcessWithoutNullStreams[] = [];
let pools: WorkerPool[] = [];

async function startFake(): Promise<ChildProcessWithoutNullStreams> {
    const proc = spawn(process.execPath, ["-e", FAKE_WORKER], { stdio: ["pipe", "pipe", "pipe"], windowsHide: true });
    started.push(proc);
    await once(proc, "spawn");
    return proc;
}

function pool(max: number, start = startFake): WorkerPool {
    const created = new WorkerPool(start, max);
    pools.push(created);
    return created;
}

afterEach(async () => {
    await Promise.all(pools.map((p) => p.close(500)));
    for (const proc of started) proc.kill();
    pools = [];
    started = [];
});

describe("WorkerPool", () => {
    it("starts no worker before the first call, and one for calls that follow each other", async () => {
        const p = pool(4);
        assert.equal(started.length, 0);
        for (let n = 0; n < 3; n++) assert.equal((await p.invoke("echo", { n }, 5_000)).n, n);
        assert.equal(started.length, 1);
    });

    it("answers a call while another one is slow", async () => {
        const p = pool(2);
        let slowDone = false;
        const slow = p.invoke("sleep", { ms: 3_000 }, 10_000).then(() => (slowDone = true));
        assert.equal((await p.invoke("echo", { n: 1 }, 5_000)).n, 1);
        assert.equal(slowDone, false);
        await slow;
    });

    it("gives each call its own answer and never starts more workers than allowed", async () => {
        const p = pool(3);
        const answers = await Promise.all(Array.from({ length: 30 }, (_, n) => p.invoke("echo", { n }, 5_000)));
        assert.deepEqual(answers.map((a) => a.n), Array.from({ length: 30 }, (_, n) => n));
        assert.ok(started.length <= 3);
        assert.equal("_request_id" in answers[0], false);
    });

    it("sends nothing to a worker that is still busy with a call that timed out", async () => {
        const p = pool(1);
        await p.invoke("echo", {}, 5_000);
        await assert.rejects(p.invoke("sleep", { ms: 1_500 }, 200), /timed out after 200ms/);
        await assert.rejects(p.invoke("echo", {}, 200), /was not run/);
        assert.equal((await p.invoke("echo", { n: 7 }, 5_000)).n, 7);
        assert.equal(started.length, 1);
    });

    it("replaces hung workers, lets them finish, and stops at the limit", async () => {
        const p = pool(2);
        const hang = () => assert.rejects(p.invoke("sleep", { ms: 4_000 }, 300), /timed out/);
        await Promise.all([hang(), hang()]);
        assert.equal((await p.invoke("echo", { n: 1 }, 2_000)).n, 1);
        await Promise.all([hang(), hang()]);
        await assert.rejects(p.invoke("echo", {}, 300), /was not run/);
        assert.equal(started.length, 4);
        await once(started[0], "exit");
        assert.equal(started[0].exitCode, 0, "it ended by itself");
        assert.equal((await p.invoke("echo", { n: 2 }, 5_000)).n, 2);
    });

    it("replaces workers that hang for good as soon as there is room", async () => {
        const p = pool(2);
        const slow = () => assert.rejects(p.invoke("sleep", { ms: 2_500 }, 200), /timed out/);
        const hang = () => assert.rejects(p.invoke("hang", {}, 200), /timed out/);
        await Promise.all([slow(), slow()]);
        await Promise.all([hang(), hang()]);
        assert.equal((await p.invoke("echo", { n: 6 }, 10_000)).n, 6);
        assert.deepEqual(started.slice(0, 2).map((proc) => proc.signalCode), [null, null], "none was killed");
    });

    it("gives no call to a worker that still works after an unreadable line, also at the limit", async () => {
        const p = pool(2);
        const noise = () => assert.rejects(p.invoke("noise", { ms: 1_500 }, 5_000));
        await Promise.all([noise(), noise()]);
        await Promise.all([noise(), noise()]);
        await assert.rejects(p.invoke("echo", {}, 200), /was not run/);
        assert.equal((await p.invoke("echo", { n: 8 }, 10_000)).n, 8);
        await assert.rejects(p.invoke("noId", {}, 5_000), /missing _request_id/);
        await assert.rejects(p.invoke("noId", { line: "null" }, 5_000), /missing _request_id/);
        assert.equal((await p.invoke("echo", { n: 9 }, 5_000)).n, 9);
    });

    it("waits for workers that are set aside when it is closed", async () => {
        const p = pool(2);
        await assert.rejects(p.invoke("sleep", { ms: 1_000 }, 200), /timed out/);
        await p.close(5_000);
        assert.equal(started[0].exitCode, 0);
    });

    it("sends nothing more to a worker after an answer that is not JSON", async () => {
        const p = pool(2);
        await assert.rejects(p.invoke("garbage", {}, 5_000));
        assert.notEqual((await p.invoke("echo", {}, 5_000)).pid, started[0].pid);
    });

    it("fails only the call of a worker that ends, and starts a new one", async () => {
        const p = pool(2);
        const other = p.invoke("sleep", { ms: 800, n: 5 }, 5_000);
        await assert.rejects(p.invoke("die", {}, 5_000), /exited \(code=3/);
        assert.equal((await other).n, 5);
        await assert.rejects(p.invoke("die", {}, 5_000), /exited/);
        assert.equal((await p.invoke("echo", { n: 2 }, 5_000)).n, 2);
    });

    it("fails a call whose answer is not JSON and goes on", async () => {
        const p = pool(1);
        await assert.rejects(p.invoke("garbage", {}, 5_000));
        assert.equal((await p.invoke("echo", { n: 3 }, 5_000)).n, 3);
    });

    it("reports a worker that cannot start, and tries again at the next call", async () => {
        let fail = true;
        const p = pool(2, () => (fail ? Promise.reject(new Error("no container")) : startFake()));
        await assert.rejects(p.invoke("echo", {}, 5_000), /no container/);
        fail = false;
        assert.equal((await p.invoke("echo", { n: 4 }, 5_000)).n, 4);
    });

    it("ends its workers when it is closed", async () => {
        const p = pool(2);
        await Promise.all([p.invoke("sleep", { ms: 100 }, 5_000), p.invoke("sleep", { ms: 100 }, 5_000)]);
        await p.close(5_000);
        assert.deepEqual(started.map((proc) => proc.exitCode), [0, 0]);
        await assert.rejects(p.invoke("echo", {}, 5_000), /shut down/);
    });
});
