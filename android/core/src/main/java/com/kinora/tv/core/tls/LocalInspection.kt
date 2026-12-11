package com.kinora.tv.core.tls

import com.kinora.tv.core.discovery.ServerIdentity
import java.security.cert.CertificateException

/**
 * A server as setup found it at a local address, or at a domain whose certificate the system's
 * trust rejects. It holds the server's identity and the root certificate it reports, which the
 * chain it presented leads to. Nothing vouches for the root yet. Setup pins it once the public
 * address confirms it or the user compares the fingerprint.
 */
data class LocalInspection(val identity: ServerIdentity, val rootCertificate: String, val sha256: String) {
    companion object {
        const val NO_ROOT = "The server could not show its certificate. Check that Caddy is running on the server."
        const val NOT_ITS_OWN =
            "The server answered with a certificate that does not match the one it reports, so someone on the network " +
                "may be intercepting it."

        /**
         * The inspection when chain, the one the server presented, leads to the root certificate in
         * identity. Throws ServerCertificateException when the root is missing or the chain does not
         * lead to it.
         */
        fun verify(identity: ServerIdentity, chain: CapturedChain?): LocalInspection {
            val pem = identity.rootCertificate ?: throw ServerCertificateException(NO_ROOT)
            val root = RootCertificates.parse(pem) ?: throw ServerCertificateException(NO_ROOT)
            val sha256 = RootCertificates.sha256(root)
            val reported = identity.rootCertificateSha256
            if (chain == null || (reported != null && !reported.equals(sha256, ignoreCase = true))) {
                throw ServerCertificateException(NOT_ITS_OWN)
            }
            try {
                PinnedTrustManager(root).checkServerTrusted(chain.certificates, chain.authType)
            } catch (_: CertificateException) {
                throw ServerCertificateException(NOT_ITS_OWN)
            }
            return LocalInspection(identity, pem, sha256)
        }
    }
}
