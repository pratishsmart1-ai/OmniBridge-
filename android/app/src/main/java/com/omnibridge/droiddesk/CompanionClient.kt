package com.omnibridge.droiddesk

import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import java.net.InetAddress
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

class CompanionClient(
    private val onState: (String, Boolean) -> Unit,
    private val onText: (String) -> Unit,
    private val onBinary: (ByteArray) -> Unit,
) {
    private var client: OkHttpClient? = null
    private var socket: WebSocket? = null

    fun connect(host: String, port: Int, fingerprint: String, token: String?) {
        disconnect()
        if (!host.matches(Regex("""(?:\d{1,3}\.){3}\d{1,3}"""))) {
            onState("Enter a private IPv4 address, not a hostname.", false)
            return
        }
        val address = try {
            InetAddress.getByName(host)
        } catch (error: Exception) {
            onState("Enter a valid private network IP address.", false)
            return
        }
        if (
            address.address.size != 4 || !address.isSiteLocalAddress ||
            address.isLoopbackAddress || address.isAnyLocalAddress || address.isLinkLocalAddress
        ) {
            onState("Only a private local-network IP address is allowed.", false)
            return
        }
        if (port !in 1..65535) {
            onState("Enter a valid port number.", false)
            return
        }

        val expected = fingerprint.lowercase().filter { it in "0123456789abcdef" }
        if (expected.length != 64) {
            onState("Paste the 64-character SHA-256 certificate fingerprint from Windows.", false)
            return
        }
        val trustManager = PinnedCertificateTrustManager(expected)
        try {
            val sslContext = SSLContext.getInstance("TLS")
            sslContext.init(null, arrayOf<TrustManager>(trustManager), SecureRandom())
            val httpClient = OkHttpClient.Builder()
                .sslSocketFactory(sslContext.socketFactory, trustManager)
                .retryOnConnectionFailure(false)
                .build()
            client = httpClient
            val request = Request.Builder()
                .url("wss://$host:$port/")
                .build()
            socket = httpClient.newWebSocket(
                request,
                object : WebSocketListener() {
                    override fun onOpen(webSocket: WebSocket, response: Response) {
                        onState("TLS connection established. Pair or authenticate.", true)
                        if (!token.isNullOrBlank()) {
                            webSocket.send("""{"type":"auth","token":${jsonString(token)}}""")
                        }
                    }

                    override fun onMessage(webSocket: WebSocket, text: String) {
                        onText(text)
                    }

                    override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                        onBinary(bytes.toByteArray())
                    }

                    override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                        onState("Disconnected: $reason", false)
                    }

                    override fun onFailure(
                        webSocket: WebSocket,
                        error: Throwable,
                        response: Response?,
                    ) {
                        onState("Connection failed: ${error.message ?: "TLS or network error"}", false)
                    }
                },
            )
        } catch (error: Exception) {
            onState("Could not create the pinned TLS connection: ${error.message}", false)
        }
    }

    fun send(text: String): Boolean = socket?.send(text) == true

    fun sendBinary(bytes: ByteArray): Boolean = socket?.send(ByteString.of(*bytes)) == true

    fun queuedBytes(): Long = socket?.queueSize() ?: 0L

    fun close() {
        socket?.close(1000, "User disconnected")
        socket = null
        client?.dispatcher?.executorService?.shutdown()
        client = null
    }

    private fun disconnect() {
        socket?.cancel()
        socket = null
        client?.dispatcher?.executorService?.shutdown()
        client = null
    }

    private class PinnedCertificateTrustManager(
        private val expectedHexFingerprint: String,
    ) : X509TrustManager {
        override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) {
            throw CertificateException("Client certificates are not used by DroidDesk.")
        }

        override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
            val certificate = chain.firstOrNull()
                ?: throw CertificateException("The Windows host did not provide a certificate.")
            certificate.checkValidity()
            val actual = MessageDigest.getInstance("SHA-256")
                .digest(certificate.encoded)
                .joinToString("") { "%02x".format(it) }
            if (!MessageDigest.isEqual(
                    actual.toByteArray(Charsets.US_ASCII),
                    expectedHexFingerprint.toByteArray(Charsets.US_ASCII),
                )
            ) {
                throw CertificateException("The Windows TLS certificate fingerprint does not match.")
            }
        }

        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }

    companion object {
        private fun jsonString(value: String): String {
            val escaped = value.replace("\\", "\\\\").replace("\"", "\\\"")
            return "\"$escaped\""
        }
    }
}
