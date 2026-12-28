package com.music.bitchord.playback.audio

import kotlin.math.exp

/** EVA RAW Live: stereo-linked contour and bounded transient recovery.
 * In-place Float32; no resampling, synthesized harmonics, or stereo widening.
 * Existing end-of-chain limiter handles any overs.
 */
class EvaRawSignature {
    private var channels = 0
    private var sub = FloatArray(0)
    private var punch = FloatArray(0)
    private var body = FloatArray(0)
    private var presence = FloatArray(0)
    private var subA = 0f
    private var punchA = 0f
    private var bodyA = 0f
    private var presenceA = 0f
    private var fastA = 0f
    private var slowA = 0f
    private var attackA = 0f
    private var releaseA = 0f
    private var contourA = 0f
    private var subEnergy = 0f
    private var totalEnergy = 0f
    private var fastPunch = 0f
    private var slowPunch = 0f
    private var fastDetail = 0f
    private var slowDetail = 0f
    private var recovery = 0f
    private var detailRecovery = 0f
    private var subCut = 0f
    private var bodyCut = 0f

    fun configure(sampleRate: Int, channelCount: Int) {
        require(sampleRate in 8000..384000)
        require(channelCount in 1..32)
        channels = channelCount
        sub = FloatArray(channels)
        punch = FloatArray(channels)
        body = FloatArray(channels)
        presence = FloatArray(channels)
        fun time(seconds: Double) = (1.0 - exp(-1.0 / (sampleRate * seconds))).toFloat()
        fun pole(hz: Double) = (1.0 - exp(-2.0 * Math.PI * hz / sampleRate)).toFloat()
        subA = pole(65.0)
        punchA = pole(180.0)
        bodyA = pole(360.0)
        presenceA = pole(minOf(3800.0, sampleRate * 0.4))
        fastA = time(0.002)
        slowA = time(0.085)
        attackA = time(0.002)
        releaseA = time(0.038)
        contourA = time(0.030)
        flush()
    }

    fun flush() {
        sub.fill(0f)
        punch.fill(0f)
        body.fill(0f)
        presence.fill(0f)
        subEnergy = 0f
        totalEnergy = 0f
        fastPunch = 0f
        slowPunch = 0f
        fastDetail = 0f
        slowDetail = 0f
        recovery = 0f
        detailRecovery = 0f
        subCut = 0f
        bodyCut = 0f
    }

    fun reset() {
        flush()
        channels = 0
    }

    fun process(samples: FloatArray, frameCount: Int) {
        if (channels == 0 || frameCount == 0) return
        require(frameCount > 0 && frameCount <= samples.size / channels)
        val invChannels = 1f / channels
        for (frame in 0 until frameCount) {
            val offset = frame * channels
            var full = 0f
            var deep = 0f
            var impact = 0f
            var detail = 0f
            for (ch in 0 until channels) {
                val x = samples[offset + ch]
                sub[ch] += subA * (x - sub[ch])
                punch[ch] += punchA * (x - punch[ch])
                body[ch] += bodyA * (x - body[ch])
                presence[ch] += presenceA * (x - presence[ch])
                val p = punch[ch] - sub[ch]
                val d = presence[ch] - body[ch]
                full += x * x
                deep += sub[ch] * sub[ch]
                impact += p * p
                detail += d * d
            }
            full *= invChannels
            deep *= invChannels
            impact *= invChannels
            detail *= invChannels
            subEnergy += slowA * (deep - subEnergy)
            totalEnergy += slowA * (full - totalEnergy)
            fastPunch += fastA * (impact - fastPunch)
            slowPunch += slowA * (impact - slowPunch)
            fastDetail += fastA * (detail - fastDetail)
            slowDetail += slowA * (detail - slowDetail)
            val dominance = (subEnergy / (totalEnergy + 1e-12f)).coerceIn(0f, 1f)
            val excess = ((dominance - 0.10f) / 0.48f).coerceIn(0f, 1f)
            val transient = ((fastPunch / (slowPunch + 1e-10f) - 1.3f) / 5f).coerceIn(0f, 1f)
            val detailTransient = ((fastDetail / (slowDetail + 1e-10f) - 1.5f) / 6f).coerceIn(0f, 1f)
            recovery += (if (transient > recovery) attackA else releaseA) * (transient - recovery)
            detailRecovery += (if (detailTransient > detailRecovery) attackA else releaseA) * (detailTransient - detailRecovery)
            subCut += contourA * ((0.16f + 0.37f * excess) - subCut)
            bodyCut += contourA * ((0.045f + 0.075f * excess) - bodyCut)
            val punchGain = 0.22f * recovery
            val detailGain = 0.10f * detailRecovery
            val effectiveSubCut = subCut * (1f - 0.45f * recovery)
            for (ch in 0 until channels) {
                val i = offset + ch
                val impactBand = punch[ch] - sub[ch]
                val bodyBand = body[ch] - punch[ch]
                val detailBand = presence[ch] - body[ch]
                samples[i] += punchGain * impactBand + detailGain * detailBand -
                    effectiveSubCut * sub[ch] - bodyCut * bodyBand
            }
        }
    }
}
