/**
 * Gallery fleet backup plans under two sets of scores (af-wipho). Read-only: it never writes to
 * the database, the photos or a drive. It runs the Gallery planner itself, not a copy of its rules.
 * Build and run: see README.md.
 */
import fs from 'fs';
import path from 'path';
import { buildFleetPhotos } from 'gallery/electron/backupPipeline';
import { placeFleetPhotos, planFleetDrive, parseFleetDrive, type FleetDrive, type FleetPhoto, type FleetResident } from 'gallery/electron/backupFleetPlan';
import { parseManifest, scanFleetDestination } from 'gallery/electron/backupManifest';
import { DEFAULT_BACKUP_CONFIG } from 'gallery/electron/backupConfig';
import { getVolumeCapacityBytes, getVolumeClusterBytes, getVolumeFreeBytes } from 'gallery/electron/backupSpace';
import { cameraFolderFromExifModel } from 'gallery/electron/cameraFolderName';
import { normalizeLensFolderName, UNKNOWN_LENS_FOLDER } from 'gallery/electron/lensFolderName';
import { toWindowsLocalFsPath } from 'gallery/electron/pathWinWsl';
import * as db from 'gallery/electron/db';

type DriveState = { name: string; source: string; drive: FleetDrive; free: number; cap: number; cluster: number; residents: FleetResident[] };
type Arm = { name: string; scores: Record<string, number>; rejected?: number[] };

const IMAGE = new Set(['.jpg', '.jpeg', '.png', '.nef', '.arw', '.cr2', '.dng', '.heic', '.webp', '.tiff', '.tif', '.raw', '.orf', '.rw2']);
const read = (f: string) => JSON.parse(fs.readFileSync(f, 'utf8'));
const stem = (r: string) => r.toLowerCase().replace(/\.[^.\\]+$/, '');

/** A drive as a saved scan recorded it: files.ndjson, volume.json and its manifest. */
function savedDrive(name: string, dir: string, manifestFile: string): DriveState {
    const volume = read(path.join(dir, 'volume.json'));
    const xmp = new Map<string, [number, number]>();
    const files: [string, number][] = [];
    for (const line of fs.readFileSync(path.join(dir, 'files.ndjson'), 'utf8').split('\n')) {
        if (!line) continue;
        const [full, size, mtime] = JSON.parse(line);
        if (!full.toLowerCase().startsWith('photos\\')) continue;
        const rel = full.slice(7);
        if (/\.xmp$/i.test(rel)) xmp.set(stem(rel), [size, mtime]);
        else if (IMAGE.has(path.extname(rel).toLowerCase())) files.push([rel, size]);
    }
    const residents = files.map(([relPath, size]) => ({ relPath, size, xmpSize: xmp.get(stem(relPath))?.[0] ?? 0, xmpMtime: xmp.get(stem(relPath))?.[1] ?? null }));
    const drive = parseFleetDrive(parseManifest(fs.readFileSync(path.join(dir, manifestFile), 'utf8')), true);
    return { name, source: 'saved scan ' + read(path.join(dir, 'inventory.json')).collectedAt, drive, free: volume.free, cap: volume.capacity, cluster: volume.clusterSize, residents };
}

async function freeze(out: string, specFile: string): Promise<void> {
    const lib = await buildFleetPhotos({
        normalizeCameraModel: (m) => { const s = cameraFolderFromExifModel(m ?? undefined); return s === 'unknown' ? '_unknown_camera' : s; },
        normalizeLensFolderName,
        isUnresolvedSyncLayout: (c, l) => c === '_unknown_camera' || l === UNKNOWN_LENS_FOLDER,
        toWindowsLocalFsPath,
    });
    fs.writeFileSync(path.join(out, 'photos.json'), JSON.stringify(lib.photos));
    const drives: DriveState[] = [];
    for (const s of read(specFile) as { name: string; dir?: string; manifest?: string; live?: string }[]) {
        if (s.dir) { drives.push(savedDrive(s.name, s.dir, s.manifest as string)); continue; }
        const target = s.live as string;
        const manifest = parseManifest(fs.readFileSync(path.join(target, 'manifest.json'), 'utf8'));
        const scan = await scanFleetDestination(target, manifest);
        drives.push({ name: s.name, source: 'live ' + new Date().toISOString(), drive: parseFleetDrive(manifest, true), free: await getVolumeFreeBytes(target) as number, cap: await getVolumeCapacityBytes(target) as number, cluster: await getVolumeClusterBytes(target), residents: scan.residents });
    }
    fs.writeFileSync(path.join(out, 'drives.json'), JSON.stringify(drives));
    console.log(JSON.stringify({ photos: lib.photos.length, skippedLayout: lib.skippedLayout, missingSource: lib.missingSource, drives: drives.map(({ residents, ...d }) => ({ ...d, residents: residents.length })) }));
}

function planArm(photos: FleetPhoto[], drives: DriveState[], arm: Arm) {
    const rejected = arm.rejected && new Set(arm.rejected);
    const lib = photos.map((p) => ({ ...p, score: arm.scores[p.id] ?? p.score, rejected: rejected ? rejected.has(p.id) : p.rejected }));
    const tiers = new Map<number, string>();
    const perDrive = drives.map((d) => {
        const placed = placeFleetPhotos(lib, d.drive, DEFAULT_BACKUP_CONFIG.mirrorTopN);
        for (const p of placed) tiers.set(p.photo.id, p.tier === 'mirror' ? 'mirror' : p.rank < 0 ? 'rejected' : 'drive' + p.owner);
        const plan = planFleetDrive({ placed, residents: d.residents, drive: d.drive, freeBytes: d.free, capacityBytes: d.cap, freeBufferFraction: DEFAULT_BACKUP_CONFIG.reserveFraction, clusterBytes: d.cluster });
        return {
            name: d.name,
            held: [...plan.present, ...plan.changed, ...plan.copies.map((c) => c.placed)].map((p) => p.photo.id).sort((a, b) => a - b),
            copies: plan.copies.map((c) => c.placed.photo.id),
            removals: plan.copies.flatMap((c) => c.evict.map((e) => e.photo.id)),
            omitted: plan.omitted.map((p) => p.photo.id),
            omittedWanted: plan.omitted.filter((p) => p.tier !== 'offshard').map((p) => p.photo.id),
        };
    });
    return { name: arm.name, tiers: Object.fromEntries(tiers), drives: perDrive };
}

(async () => {
    const [mode, out, ...rest] = process.argv.slice(2);
    if (mode === 'freeze') await freeze(out, rest[0]);
    else {
        const photos = read(path.join(out, 'photos.json')), drives = read(path.join(out, 'drives.json'));
        for (const file of rest) {
            const arm = read(file) as Arm;
            const once = JSON.stringify(planArm(photos, drives, arm));
            if (once !== JSON.stringify(planArm(photos, drives, arm))) throw new Error(arm.name + ': two runs on the same input differ');
            fs.writeFileSync(path.join(out, 'plan-' + arm.name + '.json'), once);
        }
        console.log('planned ' + rest.length + ' arms, each twice with identical results');
    }
    await db.closeConnection();
    process.exit(0);
})().catch((e) => { console.error('FAIL', e); process.exit(1); });
