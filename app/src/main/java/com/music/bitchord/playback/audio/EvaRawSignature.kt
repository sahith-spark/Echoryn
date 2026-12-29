package com.music.bitchord.playback.audio

import kotlin.math.exp

/** EVA RAW Detail V3: stereo-linked subtractive masking control.
 * No transient boosts, added bass, spatial synthesis or resampling.
 * Keeps the V10 Float32 integration and limiter contract.
 */
class EvaRawSignature {
    private var channels = 0
    private var low = FloatArray(0)
    private var body = FloatArray(0)
    private var lowA = 0f
    private var bodyA = 0f
    private var energyA = 0f
    private var contourA = 0f
    private var lowEnergy = 0f
    private var bodyEnergy = 0f
    private var totalEnergy = 0f
    private var bassCut = 0.30f
    private var bodyCut = 0.08f

    fun configure(sampleRate: Int, channelCount: Int) {
        require(sampleRate in 8000..384000)
        require(channelCount in 1..32)
        channels = channelCount
        low = FloatArray(channels)
        body = FloatArray(channels)
        fun pole(hz: Double) = (1.0 - exp(-2.0 * Math.PI * hz / sampleRate)).toFloat()
        fun time(seconds: Double) = (1.0 - exp(-1.0 / (sampleRate * seconds))).toFloat()
        lowA = pole(120.0)
        bodyA = pole(360.0)
        energyA = time(0.120)
        contourA = time(0.100)
        flush()
    }

    fun flush() {
        low.fill(0f)
        body.fill(0f)
        lowEnergy = 0f
        bodyEnergy = 0f
        totalEnergy = 0f
        bassCut = 0.30f
        bodyCut = 0.08f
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
            var bass = 0f
            var lowerMid = 0f
            for (ch in 0 until channels) {
                val x = samples[offset + ch]
                low[ch] += lowA * (x - low[ch])
                body[ch] += bodyA * (x - body[ch])
                val band = body[ch] - low[ch]
                full += x * x
                bass += low[ch] * low[ch]
                lowerMid += band * band
            }
            totalEnergy += energyA * (full * invChannels - totalEnergy)
            lowEnergy += energyA * (bass * invChannels - lowEnergy)
            bodyEnergy += energyA * (lowerMid * invChannels - bodyEnergy)
            val bassDominance = (lowEnergy / (totalEnergy + 1e-12f)).coerceIn(0f, 1f)
            val bodyDominance = (bodyEnergy / (totalEnergy + 1e-12f)).coerceIn(0f, 1f)
            val excessBass = ((bassDominance - 0.10f) / 0.60f).coerceIn(0f, 1f)
            val excessBody = ((bodyDominance - 0.025f) / 0.20f).coerceIn(0f, 1f)
            bassCut += contourA * (0.30f + 0.20f * excessBass - bassCut)
            bodyCut += contourA * (0.08f + 0.09f * excessBody - bodyCut)
            // Shared gains preserve left/right balance; no crossfeed or added content.
            for (ch in 0 until channels) {
                val i = offset + ch
                samples[i] -= bassCut * low[ch] + bodyCut * (body[ch] - low[ch])
            }
        }
    }
}
