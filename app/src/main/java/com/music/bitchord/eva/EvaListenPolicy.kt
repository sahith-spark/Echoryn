// Generated from EVA-L 0.1. Do not edit by hand.
package com.music.bitchord.eva

object EvaListenPolicy {
    enum class Evidence { REJECTED, VERIFIED, UNKNOWN }
    enum class Decision { BLOCKED, READY, WAITING }
    data class Proposal(val decision: Decision, val authorized: Boolean) {
        val canExecute: Boolean get() = decision == Decision.READY && authorized
    }
    data class Result(val knowledge: Map<String, Evidence>, val proposals: Map<String, Proposal>)
    private fun and3(vararg v: Evidence): Evidence = when {
        v.any { it == Evidence.REJECTED } -> Evidence.REJECTED
        v.all { it == Evidence.VERIFIED } -> Evidence.VERIFIED
        else -> Evidence.UNKNOWN
    }
    private fun or3(vararg v: Evidence): Evidence = when {
        v.any { it == Evidence.VERIFIED } -> Evidence.VERIFIED
        v.all { it == Evidence.REJECTED } -> Evidence.REJECTED
        else -> Evidence.UNKNOWN
    }
    private fun decide(required: Evidence, blocked: Evidence): Decision = when {
        required == Evidence.REJECTED || blocked == Evidence.VERIFIED -> Decision.BLOCKED
        required == Evidence.VERIFIED && blocked == Evidence.REJECTED -> Decision.READY
        else -> Decision.WAITING
    }
    fun evaluate(evidence: Map<String, Evidence>, authorizedActions: Set<String> = emptySet()): Result {
        val sensed = setOf("audio_ready", "source_authorized", "vocal_engine_ready", "stem_engine_ready", "processing_blocked")
        require(evidence.keys.all { it in sensed }) { "Only sensed knowledge may be supplied" }
        val k0 = evidence["audio_ready"] ?: Evidence.UNKNOWN
        val k1 = evidence["source_authorized"] ?: Evidence.UNKNOWN
        val k2 = evidence["vocal_engine_ready"] ?: Evidence.UNKNOWN
        val k3 = evidence["stem_engine_ready"] ?: Evidence.UNKNOWN
        val k4 = evidence["processing_blocked"] ?: Evidence.UNKNOWN
        val k5 = and3(k0, k1, k2)
        val k6 = and3(k0, k1, k3)
        return Result(mapOf("audio_ready" to k0, "source_authorized" to k1, "vocal_engine_ready" to k2, "stem_engine_ready" to k3, "processing_blocked" to k4, "vocal_eligible" to k5, "stem_eligible" to k6), mapOf("enable_vocal" to Proposal(decide(k5, k4), "enable_vocal" in authorizedActions), "run_stem_mix" to Proposal(decide(k6, k4), "run_stem_mix" in authorizedActions)))
    }
}
