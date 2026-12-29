#!/usr/bin/env python3
"""EVA Audio Inspector v1: local, read-only, sampled FLAC signal analysis.
Python standard library DSP; FFmpeg and FFprobe are used for native-rate decoding.
No network requests, no file conversion, no authenticity verdict.
"""
import argparse
import array
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

N = 8192
WINDOW = [0.5 - 0.5 * math.cos(2 * math.pi * i / (N - 1)) for i in range(N)]
REV = [int(f'{i:013b}'[::-1], 2) for i in range(N)]
TWIDDLES = {}
for stage in range(1, 14):
    length = 1 << stage
    TWIDDLES[length] = [complex(math.cos(-2*math.pi*k/length), math.sin(-2*math.pi*k/length)) for k in range(length//2)]


def fft_power(samples):
    a = [complex(samples[i] * WINDOW[i], 0) for i in REV]
    for length, roots in TWIDDLES.items():
        half = length // 2
        for start in range(0, N, length):
            for k, w in enumerate(roots):
                u = a[start+k]
                v = a[start+k+half]*w
                a[start+k] = u+v
                a[start+k+half] = u-v
    p = [abs(x)**2 for x in a[:N//2+1]]
    # One-sided power weights, exclude DC for bandwidth assessment.
    p[0] = 0.0
    for i in range(1, N//2):
        p[i] *= 2
    return p


def run(args, timeout=90):
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr.decode('utf-8', 'replace').strip()[-800:] or 'Decoder failed')
    return result.stdout


def db(ratio):
    return 10 * math.log10(max(ratio, 1e-30))


def inspect_file(path):
    meta = json.loads(run(['ffprobe','-v','error','-select_streams','a:0','-show_streams','-show_format','-of','json',str(path)]))
    stream = meta['streams'][0]
    if stream.get('codec_name') != 'flac':
        raise ValueError('Audio stream is not FLAC')
    rate, channels = int(stream['sample_rate']), int(stream['channels'])
    if not 8000 <= rate <= 384000 or not 1 <= channels <= 8:
        raise ValueError('Unsupported rate/channel count')
    bits = int(stream.get('bits_per_raw_sample') or stream.get('bits_per_sample') or 0) or None
    duration = float(stream.get('duration') or meta['format'].get('duration') or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('Missing duration')
    # Three distributed excerpts for tracks long enough; one excerpt for short tracks.
    span = min(3.0, duration)
    starts = [0.0] if duration < 12 else [max(0, duration*f-span/2) for f in (0.15, 0.5, 0.85)]
    sums = [0.0]*(N//2+1)
    windows = 0
    peak = sq = 0.0
    count = near = 0
    for start in starts:
        raw = run(['ffmpeg','-nostdin','-v','error','-xerror','-ss',f'{start:.6f}','-i',str(path),'-map','0:a:0','-t',f'{span:.6f}','-c:a','pcm_f32le','-f','f32le','pipe:1'])
        samples = array.array('f')
        samples.frombytes(raw)
        if sys.byteorder != 'little': samples.byteswap()
        frames = len(samples)//channels
        if not frames: continue
        for v in samples:
            if not math.isfinite(v): raise ValueError('Non-finite PCM sample')
            peak = max(peak, abs(v))
            sq += v*v
            near += abs(v) >= 0.999
            count += 1
        # Three distributed windows per excerpt per channel; no downmix cancellation.
        last = max(0, frames-N)
        for index in sorted(set((0, last//2, last))):
            for ch in range(channels):
                block = samples[index*channels+ch:(index+N)*channels:channels]
                if len(block) < N: continue
                if sum(v*v for v in block)/N < 1e-10: continue
                p = fft_power(block)
                for i,v in enumerate(p): sums[i] += v
                windows += 1
    if not count: raise ValueError('No decoded samples')
    total = sum(sums)
    def band(lo, hi):
        return sum(v for i,v in enumerate(sums) if lo <= i*rate/N < hi)
    nyquist = rate/2
    band_db = {}
    drops = []
    if total > 0:
        for threshold in (16000, 18000, 20000, 22050, 24000, 32000, 40000, 48000):
            if threshold < nyquist:
                band_db[str(threshold)] = round(db(band(threshold,nyquist+1)/total),2)
        for cutoff in (15000,16000,18000,19000,20000,22050,24000,32000,44100,48000):
            if cutoff+1200 >= nyquist: continue
            below = band(cutoff-1200,cutoff-200)
            above = band(cutoff+200,cutoff+1200)
            if below/total >= 1e-6 and db(above/max(below,1e-30)) <= -25:
                drops.append({'near_hz':cutoff,'power_drop_db':round(-db(above/below),1)})
    bandwidth99 = None
    if total > 0:
        cumulative = 0.0
        for i,v in enumerate(sums):
            cumulative += v
            if cumulative >= total*0.999:
                bandwidth99 = round(i*rate/N)
                break
    return {
        'file':str(path), 'codec':'flac','sample_rate_hz':rate,'bit_depth':bits,'channels':channels,
        'duration_seconds':round(duration,3),'sampled_seconds':round(count/(channels*rate),3),
        'spectral_windows':windows,'sample_peak_dbfs':round(db(peak**2),2) if peak else None,
        'rms_dbfs':round(db(sq/count),2) if sq else None,
        'crest_db':round(db(peak**2/(sq/count)),2) if sq else None,
        'near_full_scale_samples':near,'bandwidth_99_9_percent_hz':bandwidth99,
        'energy_above_hz_db_relative_to_total':band_db,'possible_bandwidth_drops':drops,
        'interpretation':'Sampled evidence only. FLAC encoding and high sample rate do not prove original lossless mastering. Bandwidth drops may reflect filters, recording, mastering or prior lossy encoding. No drop does not prove authenticity. Sample peak is not true peak.'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('path', type=Path, help='FLAC file or music folder')
    p.add_argument('--report', type=Path, default=Path('eva-audio-report.json'))
    args = p.parse_args()
    if not all(shutil.which(x) for x in ('ffmpeg','ffprobe')):
        p.exit(2,'FFmpeg and FFprobe not found. Install FFmpeg, reopen PowerShell, then retry.\n')
    path = args.path.expanduser().resolve()
    files = [path] if path.is_file() else sorted(x for x in path.rglob('*') if x.is_file() and x.suffix.lower()=='.flac')
    if not files: p.exit(2,'No FLAC files found.\n')
    results=[]
    for file in files:
        try:
            item=inspect_file(file)
            print(f"\n{file.name}\n  FLAC | {item['bit_depth'] or 'unknown'} bit | {item['sample_rate_hz']/1000:g} kHz | {item['channels']} ch",flush=True)
            print(f"  99.9% measured spectral energy below: {item['bandwidth_99_9_percent_hz']} Hz")
            if item['possible_bandwidth_drops']:
                for drop in item['possible_bandwidth_drops']:
                    print(f"  Bandwidth drop near {drop['near_hz']/1000:g} kHz: {drop['power_drop_db']} dB (not proof of transcoding)")
            else: print('  No qualifying abrupt bandwidth drop in sampled windows; authenticity remains unknown.')
            print(f"  Sample peak: {item['sample_peak_dbfs']} dBFS | RMS: {item['rms_dbfs']} dBFS | Crest: {item['crest_db']} dB")
        except Exception as e:
            item={'file':str(file),'error':str(e)}
            print(f'\n{file.name}: ERROR: {e}',flush=True)
        results.append(item)
    args.report.write_text(json.dumps({'tool':'EVA Audio Inspector v1','tracks':results},ensure_ascii=False,indent=2),encoding='utf-8')
    ok=sum('error' not in x for x in results)
    print(f'\nAnalyzed {ok}/{len(results)} files. Report: {args.report.resolve()}')
    return 0 if ok == len(results) else 1


if __name__=='__main__':
    sys.exit(main())
