package com.music.bitchord.eva

import java.security.KeyFactory
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.util.Base64

object EvaAddonSecurity {

    const val PROTOCOL_VERSION = 1
    const val APPLICATION_ID = "com.sahith.eva.listen"

    private const val MAX_MANIFEST_BYTES = 262144

    enum class AddonType {
        MUSIC_CATALOGUE,
        LOSSLESS_STREAMING,
        METADATA,
        LYRICS,
        STEM_MIXER
    }

    enum class SecurityResult {
        VERIFIED,
        INVALID_SIGNATURE,
        INVALID_MANIFEST,
        INVALID_KEY
    }

    fun verifyManifest(
        manifest: ByteArray,
        signatureBase64: String,
        trustedPublicKeyBase64: String
    ): SecurityResult {

        if (
            manifest.isEmpty() ||
            manifest.size > MAX_MANIFEST_BYTES
        ) {
            return SecurityResult.INVALID_MANIFEST
        }

        val publicKey = try {
            val keyBytes = Base64.getDecoder()
                .decode(trustedPublicKeyBase64)

            KeyFactory.getInstance("RSA")
                .generatePublic(
                    X509EncodedKeySpec(keyBytes)
                )
        } catch (e: Exception) {
            return SecurityResult.INVALID_KEY
        }

        return try {
            val verifier = Signature.getInstance(
                "SHA256withRSA"
            )

            verifier.initVerify(publicKey)
            verifier.update(manifest)

            val signatureBytes = Base64.getDecoder()
                .decode(signatureBase64)

            if (verifier.verify(signatureBytes)) {
                SecurityResult.VERIFIED
            } else {
                SecurityResult.INVALID_SIGNATURE
            }
        } catch (e: Exception) {
            SecurityResult.INVALID_SIGNATURE
        }
    }
}
