package com.music.bitchord.playback.audio

import kotlin.math.exp
import kotlin.math.sqrt

/** Stereo-linked adaptive subtractive contour. No added harmonics or widening. */
class EvaRawSignature {
    private var channels = 0
    private var low = FloatArray(0)
    private var body = FloatArray(0)
    private var lowA = 0f
    private var bodyA = 0f
    private var fastA = 0f
    private var slowA = 0f
    private var gainA = 0f
    private var fast = 0f
    private var slow = 0f
    private var bassEnergy = 0f
    private var totalEnergy = 0f
    private var bassCut = 0f
    private var bodyCut = 0f

    fun configure(sampleRate: Int, channelCount: Int) {
        require(sampleRate in 8000..384000)
        require(channelCount in 1..32)
        channels = channelCount
        low = FloatArray(channels)
        body = FloatArray(channels)
        fun alpha(seconds: Double) =
            (1.0 - exp(-1.0 / (sampleRate * seconds))).toFloat()
        lowA = (1.0 - exp(-2.0 * Math.PI * 105.0 / sampleRate)).toFloat()
        bodyA = (1.0 - exp(-2.0 * Math.PI * 330.0 / sampleRate)).toFloat()
        fastA = alpha(0.004)
        slowA = alpha(0.090)
        gainA = alpha(0.018)
        flush()
    }

    fun flush() {
        low.fill(0f)
        body.fill(0f)
        fast = 0f
        slow = 0f
        bassEnergy = 0f
        totalEnergy = 0f
        bassCut = 0f
        bodyCut = 0f
    }

    fun reset() {
        flush()
        channels = 0
    }

    fun process(samples: FloatArray, frameCount: Int) {
        if (channels == 0 || frameCount == 0) return
        require(frameCount > 0 && frameCount <= samples.size / channels)
        for (frame in 0 until frameCount) {
            val offset = frame * channels
            var full = 0f
            var bass = 0f
            for (ch in 0 until channels) {
                val x = samples[offset + ch]
                low[ch] += lowA * (x - low[ch])
                body[ch] += bodyA * (x - body[ch])
                full += x * x
                bass += low[ch] * low[ch]
            }
            full /= channels
            bass /= channels
            fast += fastA * (bass - fast)
            slow += slowA * (bass - slow)
            bassEnergy += slowA * (bass - bassEnergy)
            totalEnergy += slowA * (full - totalEnergy)

            val dominance = (bassEnergy / (totalEnergy + 1e-12f)).coerceIn(0f, 1f)
            val excess = ((dominance - 0.12f) / 0.55f).coerceIn(0f, 1f)
            val attack = ((sqrt(fast.coerceAtLeast(0f) / (slow.coerceAtLeast(0f) + 1e-12f)) - 1f) / 1.5f).coerceIn(0f, 1f)
            val bassTarget = (0.10f + 0.22f * excess) * (1f - 0.78f * attack)
            val bodyTarget = (0.035f + 0.075f * excess) * (1f - 0.55f * attack)
            bassCut += gainA * (bassTarget - bassCut)
            bodyCut += gainA * (bodyTarget - bodyCut)

            for (ch in 0 until channels) {
                val i = offset + ch
                val bodyBand = body[ch] - low[ch]
                samples[i] -= bassCut * low[ch] + bodyCut * bodyBand
            }
        }
    }
}
