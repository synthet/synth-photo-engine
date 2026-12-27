import { randomUUID } from "node:crypto";
import type { ChildProcessWithoutNullStreams } from "node:child_process";

type Answer = Record<string, unknown>;

interface Call {
    id: string;
    tool: string;
    args: Record<string, unknown>;
    timeoutMs: number;
    resolve: (value: Answer) => void;
    reject: (reason: Error) => void;
    timer: ReturnType<typeof setTimeout>;
}

interface Worker {
    proc: ChildProcessWithoutNullStreams;
    buffer: string;
    /** The call the worker is busy with. It stays after a timeout, because the worker still works on it. */
    call: Call | null;
    /** The caller has its error already, but the worker may still work on the call. */
    lost: boolean;
}

/**
 * Python workers for JSONL calls. A worker answers one call at a time, so with several workers a slow call
 * does not hold up the others. Workers start only when a call finds none free.
 *
 * A worker that lost track of its call is set aside: it gets no more calls, ends after its present one, and a new
 * worker can take its place. It is never ended by force, because it may be in the middle of a write.
 */
export class WorkerPool {
    private readonly workers = new Set<Worker>();
    private readonly queue: Call[] = [];
    private starting = 0;
    private readonly setAside = new Set<Worker>();
    private closed = false;
    /** A limit, so that workers that never end cannot pile up. A single worker is never set aside: its calls run in order. */
    private readonly maxSetAside: number;

    constructor(
        private readonly startWorker: () => Promise<ChildProcessWithoutNullStreams>,
        private readonly maxWorkers: number,
    ) {
        this.maxSetAside = maxWorkers > 1 ? maxWorkers : 0;
    }

    invoke(tool: string, args: Record<string, unknown>, timeoutMs: number): Promise<Answer> {
        if (this.closed) return Promise.reject(new Error("vexlum Python worker shut down"));
        return new Promise((resolve, reject) => {
            const call: Call = {
                id: randomUUID(),
                tool,
                args,
                timeoutMs,
                resolve,
                reject,
                timer: setTimeout(() => {
                    this.queue.splice(this.queue.indexOf(call), 1);
                    reject(new Error(`vexlum tool '${tool}' was not run: no worker was free for ${timeoutMs}ms`));
                }, timeoutMs),
            };
            this.queue.push(call);
            this.pump();
        });
    }

    /** Start the first worker before the first call. */
    warm(): void {
        if (this.workers.size + this.starting === 0) void this.addWorker();
    }

    /** Workers end after their present call when their input ends. Resolves when all have ended, or after `waitMs`. */
    async close(waitMs = 0): Promise<void> {
        this.closed = true;
        const error = new Error("vexlum Python worker shut down");
        const ended = [...this.workers, ...this.setAside].map((worker) => {
            this.fail(worker, error);
            return new Promise<void>((resolve) => {
                worker.proc.once("exit", () => resolve());
                if (!worker.proc.stdin.writableEnded) worker.proc.stdin.end("__shutdown__\n");
            });
        });
        this.failQueue(error);
        if (waitMs > 0) {
            await Promise.race([Promise.all(ended), new Promise((resolve) => setTimeout(resolve, waitMs).unref())]);
        }
    }

    private pump(): void {
        for (const worker of this.workers) {
            if (this.queue.length === 0) return;
            if (!worker.call) this.send(worker, this.queue.shift() as Call);
        }
        while (this.starting < this.queue.length && this.workers.size + this.starting < this.maxWorkers) {
            void this.addWorker();
        }
    }

    private async addWorker(): Promise<void> {
        this.starting++;
        let proc: ChildProcessWithoutNullStreams;
        try {
            proc = await this.startWorker();
        } catch (err) {
            this.starting--;
            console.error(`vexlum: no worker started: ${err instanceof Error ? err.message : String(err)}`);
            // Other workers can still take the waiting calls.
            if (this.workers.size + this.starting === 0) this.failQueue(err instanceof Error ? err : new Error(String(err)));
            return;
        }
        this.starting--;
        if (this.closed) {
            proc.stdin.end();
            return;
        }

        const worker: Worker = { proc, buffer: "", call: null, lost: false };
        this.workers.add(worker);
        proc.stdout.setEncoding("utf8");
        proc.stdout.on("data", (chunk: string) => this.read(worker, chunk));
        proc.stderr.on("data", (chunk: Buffer | string) => process.stderr.write(String(chunk)));
        // Without a listener, writing to a worker that has just ended would end this process too.
        proc.stdin.on("error", (err) => this.fail(worker, err));
        proc.on("error", (err) => this.fail(worker, err));
        proc.on("exit", (code, signal) => {
            this.workers.delete(worker);
            this.fail(worker, new Error(`vexlum Python worker exited (code=${code ?? "null"}, signal=${signal ?? "null"})`));
            this.pump();
        });
        this.pump();
    }

    private send(worker: Worker, call: Call): void {
        clearTimeout(call.timer);
        call.timer = setTimeout(
            () => this.lose(worker, new Error(`vexlum tool '${call.tool}' timed out after ${call.timeoutMs}ms`)),
            call.timeoutMs,
        );
        worker.call = call;
        worker.proc.stdin.write(JSON.stringify({ id: call.id, tool: call.tool, args: call.args }) + "\n");
    }

    private read(worker: Worker, chunk: string): void {
        worker.buffer += chunk;
        for (let end = worker.buffer.indexOf("\n"); end >= 0; end = worker.buffer.indexOf("\n")) {
            const line = worker.buffer.slice(0, end).trim();
            worker.buffer = worker.buffer.slice(end + 1);
            if (line) this.answer(worker, line);
        }
        this.pump();
    }

    private answer(worker: Worker, line: string): void {
        let payload: Answer;
        try {
            payload = JSON.parse(line) as Answer;
        } catch (err) {
            this.unreadable(worker, err instanceof Error ? err : new Error(String(err)));
            return;
        }
        const { _request_id: id, ...rest } = payload ?? {};
        if (typeof id !== "string" || !id) {
            this.unreadable(worker, new Error("Python worker response missing _request_id"));
            return;
        }
        if (worker.call?.id !== id) return;
        clearTimeout(worker.call.timer);
        worker.call.resolve(rest);
        worker.call = null;
        worker.lost = false;
    }

    /** The line can be the answer or only noise. A single worker goes on; in a shared pool nobody has to wait behind it. */
    private unreadable(worker: Worker, error: Error): void {
        if (this.maxSetAside === 0) this.fail(worker, error);
        else this.lose(worker, error);
    }

    private lose(worker: Worker, error: Error): void {
        if (!worker.call) return;
        clearTimeout(worker.call.timer);
        worker.call.reject(error);
        worker.lost = true;
        this.replaceLost();
    }

    /** Runs again whenever a worker that was set aside has ended, because that makes room for the next one. */
    private replaceLost(): void {
        if (this.closed) return;
        for (const worker of this.workers) {
            if (this.setAside.size >= this.maxSetAside) break;
            if (!worker.lost) continue;
            this.workers.delete(worker);
            this.setAside.add(worker);
            worker.proc.once("exit", () => {
                this.setAside.delete(worker);
                this.replaceLost();
            });
            worker.proc.stdin.end("__shutdown__\n");
        }
        this.pump();
    }

    private fail(worker: Worker, error: Error): void {
        if (!worker.call) return;
        clearTimeout(worker.call.timer);
        worker.call.reject(error);
        worker.call = null;
        worker.lost = false;
    }

    private failQueue(error: Error): void {
        for (const call of this.queue.splice(0)) {
            clearTimeout(call.timer);
            call.reject(error);
        }
    }
}
