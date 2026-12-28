package com.music.bitchord.eva

import android.content.Context
import org.json.JSONObject
import java.io.ByteArrayOutputStream

object EvaAddonRegistry {

    private const val DIRECTORY = "eva-addons"
    private const val MAX_BYTES = 262144

    enum class Status {
        VERIFIED,
        NOT_CONFIGURED,
        REJECTED
    }

    data class Addon(
        val id: String,
        val type: EvaAddonSecurity.AddonType,
        val version: Int,
        val enabled: Boolean
    )

    data class RegistryResult(
        val status: Status,
        val addons: List<Addon> = emptyList()
    )

    private val approvedAddons = mapOf(
        "eva.catalogue" to
            EvaAddonSecurity.AddonType.MUSIC_CATALOGUE,

        "eva.lossless" to
            EvaAddonSecurity.AddonType.LOSSLESS_STREAMING,

        "eva.metadata" to
            EvaAddonSecurity.AddonType.METADATA,

        "eva.lyrics" to
            EvaAddonSecurity.AddonType.LYRICS,

        "eva.stems" to
            EvaAddonSecurity.AddonType.STEM_MIXER
    )

    private fun readAsset(
        context: Context,
        filename: String,
        limit: Int
    ): ByteArray {
        return context.assets.open(
            "$DIRECTORY/$filename"
        ).use { input ->

            val output = ByteArrayOutputStream()
            val buffer = ByteArray(4096)
            var total = 0

            while (true) {
                val count = input.read(buffer)
                if (count == -1) break

                total += count

                require(total <= limit) {
                    "Asset size limit exceeded"
                }

                output.write(buffer, 0, count)
            }

            output.toByteArray()
        }
    }

    fun load(context: Context): RegistryResult {

        val trustedKey = try {
            readAsset(
                context,
                "trusted-public-key.txt",
                8192
            ).toString(Charsets.UTF_8).trim()
        } catch (_: Exception) {
            return RegistryResult(Status.NOT_CONFIGURED)
        }

        return try {

            val manifest = readAsset(
                context,
                "manifest.json",
                MAX_BYTES
            )

            val signature = readAsset(
                context,
                "manifest.sig",
                8192
            ).toString(Charsets.UTF_8).trim()

            val verification =
                EvaAddonSecurity.verifyManifest(
                    manifest,
                    signature,
                    trustedKey
                )

            require(
                verification ==
                    EvaAddonSecurity.SecurityResult.VERIFIED
            )

            val root = JSONObject(
                manifest.toString(Charsets.UTF_8)
            )

            require(root.getString("protocol") == "EPAE")

            require(
                root.getInt("protocolVersion") ==
                    EvaAddonSecurity.PROTOCOL_VERSION
            )

            require(
                root.getString("applicationId") ==
                    EvaAddonSecurity.APPLICATION_ID
            )

            require(
                root.getString("distribution") == "private"
            )

            val entries = root.getJSONArray("addons")

            require(entries.length() <= approvedAddons.size)

            val seenIds = mutableSetOf<String>()
            val addons = mutableListOf<Addon>()

            for (index in 0 until entries.length()) {

                val item = entries.getJSONObject(index)

                val id = item.getString("id")
                val version = item.getInt("version")

                require(seenIds.add(id))
                require(version > 0)

                val approvedType =
                    requireNotNull(approvedAddons[id])

                require(
                    item.getString("type") ==
                        approvedType.name
                )

                addons.add(
                    Addon(
                        id = id,
                        type = approvedType,
                        version = version,
                        enabled = item.getBoolean("enabled")
                    )
                )
            }

            RegistryResult(
                Status.VERIFIED,
                addons.toList()
            )

        } catch (_: Exception) {
            RegistryResult(Status.REJECTED)
        }
    }
}
