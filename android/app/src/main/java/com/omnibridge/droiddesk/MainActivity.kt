package com.omnibridge.droiddesk

import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.os.SystemClock
import android.provider.OpenableColumns
import android.provider.Settings
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.net.wifi.WifiManager
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import kotlin.math.min

class MainActivity : ComponentActivity() {
    private val uiHandler = Handler(Looper.getMainLooper())
    private lateinit var client: CompanionClient
    private lateinit var tokenVault: TokenVault
    private lateinit var connectionPreferences: android.content.SharedPreferences
    private lateinit var hostInput: EditText
    private lateinit var portInput: EditText
    private lateinit var fingerprintInput: EditText
    private lateinit var pairingCodeInput: EditText
    private lateinit var statusView: TextView
    private lateinit var latencyView: TextView
    private lateinit var transferView: TextView
    private lateinit var screenPreview: ImageView
    private lateinit var clipboardManager: ClipboardManager
    private lateinit var autoReconnect: CheckBox
    private lateinit var clipboardAllowed: CheckBox
    private lateinit var remoteControlAllowed: CheckBox
    private lateinit var windowsControlAllowed: CheckBox
    private var socketOpen = false
    private var authenticated = false
    private var userRequestedDisconnect = false
    private var reconnectAttempt = 0
    private var pingStartedAt = 0L
    private var remoteClipboardText: String? = null
    private var clipboardListenerRegistered = false
    private val clipboardListener = ClipboardManager.OnPrimaryClipChangedListener {
        syncPhoneClipboard()
    }
    private var uploadLauncher = registerForActivityResult(
        ActivityResultContracts.OpenDocument(),
    ) { uri ->
        if (uri != null) uploadFile(uri)
    }
    private var screenCaptureLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        if (result.resultCode == RESULT_OK && result.data != null) {
            startPhoneScreenCapture(result.resultCode, result.data!!)
        } else {
            showStatus("Phone screen sharing was not approved.")
        }
    }

    private data class IncomingFile(
        val name: String,
        val expectedSize: Long,
        val file: java.io.File,
        val output: java.io.FileOutputStream,
        var receivedSize: Long = 0,
        val startedAt: Long = SystemClock.elapsedRealtime(),
    )

    private val incomingFiles = ConcurrentHashMap<String, IncomingFile>()
    private val fileExecutor = Executors.newSingleThreadExecutor()
    private var mediaProjection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var imageThread: HandlerThread? = null
    private var lastScreenFrameAt = 0L
    private var reconnectRunnable: Runnable? = null
    private var pingRunnable: Runnable? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        tokenVault = TokenVault(this)
        connectionPreferences = getSharedPreferences("companion_connection", Context.MODE_PRIVATE)
        client = CompanionClient(
            onState = { message, connected ->
                runOnUiThread {
                    socketOpen = connected
                    val address = hostInput.text.toString().trim()
                    showStatus(if (connected) "$message ($address)" else message)
                    if (connected) {
                        reconnectAttempt = 0
                    } else {
                        authenticated = false
                        stopPingLoop()
                        stopPhoneScreenCapture()
                        scheduleReconnect()
                    }
                }
            },
            onText = { message ->
                val type = runCatching { JSONObject(message).optString("type") }.getOrNull()
                if (type in setOf("file_start", "file_chunk", "file_end")) {
                    fileExecutor.execute { handleTextMessage(message) }
                } else {
                    runOnUiThread { handleTextMessage(message) }
                }
            },
            onBinary = { frame -> runOnUiThread { showScreenFrame(frame) } },
        )
        setContentView(buildLayout())
        clipboardManager = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        clipboardManager.addPrimaryClipChangedListener(clipboardListener)
        clipboardListenerRegistered = true
    }

    private fun buildLayout(): View {
        val scroll = ScrollView(this)
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 24, 24, 32)
        }
        scroll.addView(content)

        content.addView(label("DroidDesk Android Companion", 24f, bold = true))
        content.addView(label(
            "Connect to the Windows app on the same private Wi-Fi network. Verify the TLS fingerprint shown by Windows before pairing.",
            15f,
        ))

        hostInput = input(
            "Windows private IP (example: 192.168.1.8)",
            connectionPreferences.getString("host", "") ?: "",
        )
        portInput = input(
            "Port",
            connectionPreferences.getString("port", "38973") ?: "38973",
            number = true,
        )
        fingerprintInput = input(
            "Windows TLS SHA-256 fingerprint",
            connectionPreferences.getString("fingerprint", "") ?: "",
        )
        pairingCodeInput = input("Pairing code from Windows", number = true)
        content.addView(hostInput)
        content.addView(portInput)
        content.addView(fingerprintInput)
        content.addView(pairingCodeInput)

        val discoveryRow = row()
        discoveryRow.addView(button("Discover Windows PC") { discoverHosts() })
        discoveryRow.addView(button("Connect / Reconnect") { connectToHost() })
        content.addView(discoveryRow)

        val pairRow = row()
        pairRow.addView(button("Pair this phone") { pairWithHost() })
        pairRow.addView(button("Disconnect") { disconnect() })
        content.addView(pairRow)
        content.addView(button("Forget this phone's saved pairing") {
            userRequestedDisconnect = true
            tokenVault.clear()
            client.close()
            socketOpen = false
            authenticated = false
            stopPingLoop()
            showStatus("Saved pairing removed. Reconnect and pair again.")
        })

        autoReconnect = CheckBox(this).apply {
            text = "Offer automatic reconnect on Wi-Fi interruption"
            isChecked = true
        }
        content.addView(autoReconnect)

        statusView = label("Disconnected.", 16f)
        latencyView = label("Latency: —", 14f)
        content.addView(statusView)
        content.addView(latencyView)
        transferView = label("Transfer speed: —", 14f)
        content.addView(transferView)

        content.addView(label("Files", 20f, bold = true))
        content.addView(button("Send a file to Windows") {
            if (!authenticated) showStatus("Connect and pair this phone first.")
            else uploadLauncher.launch(arrayOf("*/*"))
        })
        content.addView(button("View received files") { showReceivedFiles() })

        content.addView(label("Clipboard", 20f, bold = true))
        clipboardAllowed = CheckBox(this).apply {
            text = "Allow clipboard synchronization while DroidDesk is open"
        }
        content.addView(clipboardAllowed)
        content.addView(button("Send phone clipboard to Windows") { sendClipboard() })

        content.addView(label("Screen sharing", 20f, bold = true))
        content.addView(button("Share phone screen with Windows") {
            requestPhoneScreenCapture()
        })
        content.addView(button("Stop phone screen sharing") {
            stopPhoneScreenCapture()
        })
        screenPreview = ImageView(this).apply {
            adjustViewBounds = true
            scaleType = ImageView.ScaleType.FIT_CENTER
            minimumHeight = 220
            contentDescription = "Shared Windows screen preview"
        }
        content.addView(screenPreview, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            280,
        ))

        content.addView(label("Remote PC control", 20f, bold = true))
        remoteControlAllowed = CheckBox(this).apply {
            text = "Allow this phone to control the paired PC"
        }
        content.addView(remoteControlAllowed)
        content.addView(label("Windows-to-phone control", 20f, bold = true))
        windowsControlAllowed = CheckBox(this).apply {
            text = "Allow the paired Windows PC to control this phone"
        }
        content.addView(windowsControlAllowed)
        content.addView(button("Enable Android Accessibility permission") {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        })
        val pad = TextView(this).apply {
            text = "Touch here to move the PC pointer; lift to click"
            gravity = Gravity.CENTER
            setBackgroundColor(0xFFE1E6EF.toInt())
            setTextColor(0xFF17202D.toInt())
            minHeight = 150
            setOnTouchListener { view, event ->
                if (!remoteControlAllowed.isChecked || !authenticated) {
                    if (event.action == MotionEvent.ACTION_DOWN) {
                        showStatus("Enable remote control on both devices first.")
                    }
                    return@setOnTouchListener true
                }
                when (event.action) {
                    MotionEvent.ACTION_DOWN, MotionEvent.ACTION_MOVE -> {
                        sendRemoteInput(
                            JSONObject()
                                .put("action", "move")
                                .put("x", (event.x / view.width).coerceIn(0f, 1f).toDouble())
                                .put("y", (event.y / view.height).coerceIn(0f, 1f).toDouble()),
                        )
                    }
                    MotionEvent.ACTION_UP -> {
                        sendRemoteInput(
                            JSONObject().put("action", "click").put("button", "left"),
                        )
                    }
                }
                true
            }
        }
        content.addView(pad)

        val keyRow = row()
        keyRow.addView(button("Enter") { sendVirtualKey(0x0D) })
        keyRow.addView(button("Backspace") { sendVirtualKey(0x08) })
        keyRow.addView(button("Esc") { sendVirtualKey(0x1B) })
        content.addView(keyRow)
        return scroll
    }

    private fun input(hintText: String, value: String = "", number: Boolean = false): EditText {
        return EditText(this).apply {
            hint = hintText
            setText(value)
            if (number) inputType = android.text.InputType.TYPE_CLASS_NUMBER
            maxLines = 1
        }
    }

    private fun label(text: String, size: Float, bold: Boolean = false): TextView {
        return TextView(this).apply {
            this.text = text
            textSize = size
            if (bold) setTypeface(typeface, android.graphics.Typeface.BOLD)
            setPadding(0, 12, 0, 12)
        }
    }

    private fun row(): LinearLayout = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
    }

    private fun button(text: String, onClick: () -> Unit): Button {
        return Button(this).apply {
            this.text = text
            setOnClickListener { onClick() }
            layoutParams = LinearLayout.LayoutParams(
                0,
                LinearLayout.LayoutParams.WRAP_CONTENT,
                1f,
            )
        }
    }

    private fun discoverHosts() {
        showStatus("Searching this Wi-Fi network for DroidDesk...")
        Thread {
            val found = linkedMapOf<String, JSONObject>()
            val multicastLock = (getSystemService(Context.WIFI_SERVICE) as WifiManager)
                .createMulticastLock("droiddesk-discovery")
            try {
                multicastLock.setReferenceCounted(false)
                multicastLock.acquire()
                DatagramSocket().use { socket ->
                    socket.broadcast = true
                    socket.soTimeout = 500
                    val request = "DROIDDESK_DISCOVER_V1".toByteArray(Charsets.UTF_8)
                    val broadcast = InetAddress.getByName("255.255.255.255")
                    val deadline = SystemClock.elapsedRealtime() + 2500
                    while (SystemClock.elapsedRealtime() < deadline) {
                        socket.send(DatagramPacket(request, request.size, broadcast, 38974))
                        val buffer = ByteArray(2048)
                        val response = DatagramPacket(buffer, buffer.size)
                        try {
                            socket.receive(response)
                            val host = JSONObject(
                                String(response.data, 0, response.length, Charsets.UTF_8),
                            )
                            if (host.optString("name") == "DroidDesk") {
                                found["${host.optString("host")}:${host.optInt("port")}"] = host
                            }
                        } catch (_: java.net.SocketTimeoutException) {
                            continue
                        }
                    }
                }
            } catch (error: Exception) {
                runOnUiThread { showStatus("Discovery failed: ${error.message}") }
                return@Thread
            } finally {
                if (multicastLock.isHeld) multicastLock.release()
            }
            runOnUiThread {
                if (found.isEmpty()) {
                    showStatus("No DroidDesk PC found. Enter its private IP and port manually.")
                    return@runOnUiThread
                }
                val choices = found.keys.toTypedArray()
                AlertDialog.Builder(this)
                    .setTitle("Select a Windows PC")
                    .setItems(choices) { _, index ->
                        val host = found[choices[index]] ?: return@setItems
                        hostInput.setText(host.optString("host"))
                        portInput.setText(host.optInt("port").toString())
                        showStatus("Found the PC. Verify its fingerprint against Windows.")
                    }
                    .show()
            }
        }.start()
    }

    private fun connectToHost() {
        userRequestedDisconnect = false
        reconnectRunnable?.let(uiHandler::removeCallbacks)
        val host = hostInput.text.toString().trim()
        val port = portInput.text.toString().toIntOrNull() ?: 38973
        connectionPreferences.edit()
            .putString("host", host)
            .putString("port", port.toString())
            .putString("fingerprint", fingerprintInput.text.toString().trim())
            .apply()
        val token = tokenVault.read()
        client.connect(host, port, fingerprintInput.text.toString(), token)
    }

    private fun pairWithHost() {
        if (!socketOpen) {
            showStatus("Connect to the Windows PC before pairing.")
            return
        }
        val code = pairingCodeInput.text.toString().trim()
        if (!code.matches(Regex("\\d{6}"))) {
            showStatus("Enter the six-digit pairing code from Windows.")
            return
        }
        client.send(
            JSONObject()
                .put("type", "pair")
                .put("code", code)
                .put("device_name", "${Build.MANUFACTURER} ${Build.MODEL}")
                .toString(),
        )
        pairingCodeInput.text.clear()
        showStatus("Pair request sent over the pinned TLS connection.")
    }

    private fun disconnect() {
        userRequestedDisconnect = true
        reconnectRunnable?.let(uiHandler::removeCallbacks)
        client.close()
        socketOpen = false
        authenticated = false
        stopPingLoop()
        stopPhoneScreenCapture()
        showStatus("Disconnected.")
    }

    private fun scheduleReconnect() {
        if (userRequestedDisconnect || !autoReconnect.isChecked || hostInput.text.isBlank()) return
        reconnectRunnable?.let(uiHandler::removeCallbacks)
        val delay = min(3000L shl reconnectAttempt.coerceAtMost(3), 15000L)
        reconnectAttempt += 1
        reconnectRunnable = Runnable { connectToHost() }
        uiHandler.postDelayed(reconnectRunnable!!, delay)
    }

    private fun startPingLoop() {
        stopPingLoop()
        pingRunnable = object : Runnable {
            override fun run() {
                if (!socketOpen) return
                pingStartedAt = SystemClock.elapsedRealtime()
                client.send(JSONObject().put("type", "ping").put("sent_at", pingStartedAt).toString())
                uiHandler.postDelayed(this, 5000)
            }
        }
        uiHandler.post(pingRunnable!!)
    }

    private fun stopPingLoop() {
        pingRunnable?.let(uiHandler::removeCallbacks)
        pingRunnable = null
    }

    private fun handleTextMessage(raw: String) {
        val message = try {
            JSONObject(raw)
        } catch (_: Exception) {
            showStatus("Received an invalid message from Windows.")
            return
        }
        when (message.optString("type")) {
            "paired" -> {
                val token = message.optString("token")
                if (token.isNotBlank()) {
                    tokenVault.save(token)
                    authenticated = true
                    startPingLoop()
                    showStatus("This phone is securely paired and connected.")
                } else {
                    showStatus("Windows returned an invalid pairing response.")
                }
            }
            "authenticated" -> {
                authenticated = true
                startPingLoop()
                showStatus("Securely authenticated with Windows.")
            }
            "error" -> showStatus(message.optString("message", "Windows rejected the request."))
            "pong" -> {
                val latency = SystemClock.elapsedRealtime() - pingStartedAt
                latencyView.text = "Latency: $latency ms"
            }
            "ping" -> client.send(JSONObject().put("type", "pong").toString())
            "clipboard" -> {
                if (clipboardAllowed.isChecked) {
                    val text = message.optString("text")
                    remoteClipboardText = text
                    clipboardManager.setPrimaryClip(ClipData.newPlainText("DroidDesk", text))
                    uiHandler.post {
                        if (remoteClipboardText == text) remoteClipboardText = null
                    }
                }
            }
            "file_start" -> startIncomingFile(message)
            "file_chunk" -> writeIncomingChunk(message)
            "file_end" -> finishIncomingFile(message)
            "transfer_complete" -> showStatus("Windows received the file successfully.")
            "android_input" -> handleWindowsInput(message.optJSONObject("event"))
        }
    }

    private fun handleWindowsInput(event: JSONObject?) {
        if (!windowsControlAllowed.isChecked || !authenticated) {
            showStatus("Windows control is disabled on this phone.")
            return
        }
        val service = RemoteAccessibilityService.active
        if (service == null) {
            showStatus("Enable DroidDesk in Android Accessibility settings first.")
            return
        }
        val accepted = when (event?.optString("action")) {
            "tap" -> service.tap(
                event.optDouble("x", -1.0),
                event.optDouble("y", -1.0),
            )
            "text" -> service.setFocusedText(event.optString("text"))
            else -> false
        }
        if (!accepted) {
            showStatus("Android Accessibility could not apply the requested action.")
        }
    }

    private fun startIncomingFile(message: JSONObject) {
        val id = message.optString("id")
        val name = message.optString("name")
        val size = message.optLong("size", -1)
        if (
            id.isBlank() || name.isBlank() || name.contains('/') || name.contains('\\') ||
            name == "." || name == ".." || name.toByteArray(Charsets.UTF_8).size > 200 ||
            size !in 0..(2L * 1024 * 1024 * 1024)
        ) {
            showStatus("Windows sent invalid file details.")
            return
        }
        try {
            val directory = java.io.File(filesDir, "Received").apply { mkdirs() }
            val file = java.io.File(directory, "${UUID.randomUUID()}_$name")
            incomingFiles[id] = IncomingFile(name, size, file, file.outputStream())
            runOnUiThread { showStatus("Receiving $name...") }
        } catch (error: Exception) {
            runOnUiThread {
                showStatus("Could not prepare the received file: ${error.message}")
            }
        }
    }

    private fun writeIncomingChunk(message: JSONObject) {
        val transfer = incomingFiles[message.optString("id")] ?: return
        try {
            val chunk = android.util.Base64.decode(
                message.getString("data"),
                android.util.Base64.DEFAULT,
            )
            if (transfer.receivedSize + chunk.size > transfer.expectedSize) {
                throw IllegalArgumentException("File data exceeds the declared size.")
            }
            transfer.output.write(chunk)
            transfer.receivedSize += chunk.size
        } catch (error: Exception) {
            abortIncomingFile(message.optString("id"))
            runOnUiThread { showStatus("File transfer failed: ${error.message}") }
        }
    }

    private fun finishIncomingFile(message: JSONObject) {
        val id = message.optString("id")
        val transfer = incomingFiles.remove(id) ?: return
        try {
            transfer.output.close()
            if (transfer.receivedSize != transfer.expectedSize) {
                transfer.file.delete()
                runOnUiThread { showStatus("File transfer was incomplete.") }
                return
            }
            val elapsed = (SystemClock.elapsedRealtime() - transfer.startedAt).coerceAtLeast(1)
            val rate = formatRate(transfer.receivedSize * 1000 / elapsed)
            runOnUiThread {
                transferView.text = "Transfer speed: $rate"
                showStatus("Received ${transfer.name} (${transfer.receivedSize} bytes).")
            }
        } catch (error: Exception) {
            transfer.file.delete()
            runOnUiThread {
                showStatus("Could not finish the received file: ${error.message}")
            }
        }
    }

    private fun abortIncomingFile(id: String) {
        incomingFiles.remove(id)?.let {
            runCatching { it.output.close() }
            it.file.delete()
        }
    }

    private fun uploadFile(uri: android.net.Uri) {
        Thread {
            try {
                val name = contentResolver.query(uri, null, null, null, null)?.use { cursor ->
                    if (cursor.moveToFirst()) {
                        val column = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                        if (column >= 0) cursor.getString(column) else null
                    } else null
                } ?: "phone-file"
                val safeName = name.replace("/", "_").replace("\\", "_")
                if (safeName.toByteArray(Charsets.UTF_8).size > 200) {
                    runOnUiThread { showStatus("The selected filename is too long.") }
                    return@Thread
                }
                val size = contentResolver.openAssetFileDescriptor(uri, "r")?.use { it.length }
                    ?: -1L
                if (size < 0 || size > 2L * 1024 * 1024 * 1024) {
                    runOnUiThread { showStatus("The file size is unavailable or exceeds 2 GiB.") }
                    return@Thread
                }
                val id = UUID.randomUUID().toString().replace("-", "")
                val transferStartedAt = SystemClock.elapsedRealtime()
                if (!client.send(
                        JSONObject()
                            .put("type", "file_start")
                            .put("id", id)
                            .put("name", safeName)
                            .put("size", size)
                            .toString(),
                    )
                ) {
                    runOnUiThread { showStatus("Could not start the file transfer.") }
                    return@Thread
                }
                contentResolver.openInputStream(uri)?.use { input ->
                    val buffer = ByteArray(24 * 1024)
                    while (true) {
                        val count = input.read(buffer)
                        if (count < 0) break
                        while (client.queuedBytes() > 1024 * 1024 && authenticated) {
                            Thread.sleep(10)
                        }
                        if (!authenticated) {
                            throw IllegalStateException("Connection lost during transfer.")
                        }
                        val data = android.util.Base64.encodeToString(
                            buffer.copyOf(count),
                            android.util.Base64.NO_WRAP,
                        )
                        if (!client.send(
                                JSONObject()
                                    .put("type", "file_chunk")
                                    .put("id", id)
                                    .put("data", data)
                                    .toString(),
                            )
                        ) throw IllegalStateException("Connection lost during transfer.")
                    }
                } ?: throw IllegalStateException("Could not open the selected file.")
                client.send(JSONObject().put("type", "file_end").put("id", id).toString())
                val elapsed = (SystemClock.elapsedRealtime() - transferStartedAt).coerceAtLeast(1)
                val rate = size * 1000 / elapsed
                runOnUiThread {
                    transferView.text = "Transfer speed: ${formatRate(rate)}"
                    showStatus("Sent $safeName to Windows.")
                }
            } catch (error: Exception) {
                runOnUiThread { showStatus("File transfer failed: ${error.message}") }
            }
        }.start()
    }

    private fun sendClipboard() {
        if (!authenticated) {
            showStatus("Connect and pair this phone first.")
            return
        }
        val text = clipboardManager.primaryClip?.getItemAt(0)?.coerceToText(this)?.toString()
        if (text == null) {
            showStatus("The phone clipboard does not contain text.")
            return
        }
        if (text.toByteArray(Charsets.UTF_8).size > 65536) {
            showStatus("Clipboard text exceeds 64 KiB.")
            return
        }
        client.send(JSONObject().put("type", "clipboard").put("text", text).toString())
    }

    private fun syncPhoneClipboard() {
        if (!clipboardAllowed.isChecked || !authenticated) return
        val text = clipboardManager.primaryClip?.getItemAt(0)?.coerceToText(this)?.toString()
            ?: return
        if (remoteClipboardText == text) {
            remoteClipboardText = null
            return
        }
        if (text.toByteArray(Charsets.UTF_8).size > 65536) return
        client.send(JSONObject().put("type", "clipboard").put("text", text).toString())
    }

    private fun showReceivedFiles() {
        val directory = java.io.File(filesDir, "Received")
        val files = directory.listFiles()?.filter { it.isFile }?.sortedByDescending {
            it.lastModified()
        }.orEmpty()
        if (files.isEmpty()) {
            showStatus("No files have been received yet.")
            return
        }
        AlertDialog.Builder(this)
            .setTitle("Received files")
            .setItems(files.map { it.name }.toTypedArray()) { _, index ->
                shareReceivedFile(files[index])
            }
            .show()
    }

    private fun shareReceivedFile(file: java.io.File) {
        try {
            val uri = FileProvider.getUriForFile(this, "$packageName.files", file)
            val intent = Intent(Intent.ACTION_SEND).apply {
                type = contentResolver.getType(uri) ?: "*/*"
                putExtra(Intent.EXTRA_STREAM, uri)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            startActivity(Intent.createChooser(intent, "Open or share ${file.name}"))
        } catch (error: Exception) {
            showStatus("Could not open ${file.name}: ${error.message}")
        }
    }

    private fun formatRate(bytesPerSecond: Long): String = when {
        bytesPerSecond >= 1024 * 1024 -> "%.1f MB/s".format(bytesPerSecond / (1024.0 * 1024))
        bytesPerSecond >= 1024 -> "%.1f KB/s".format(bytesPerSecond / 1024.0)
        else -> "$bytesPerSecond B/s"
    }

    private fun sendRemoteInput(event: JSONObject) {
        if (!authenticated || !remoteControlAllowed.isChecked) return
        client.send(JSONObject().put("type", "remote_input").put("event", event).toString())
    }

    private fun sendVirtualKey(key: Int) {
        if (!remoteControlAllowed.isChecked || !authenticated) {
            showStatus("Enable remote control on both devices first.")
            return
        }
        sendRemoteInput(
            JSONObject().put("action", "key").put("key", key).put("pressed", true),
        )
        sendRemoteInput(
            JSONObject().put("action", "key").put("key", key).put("pressed", false),
        )
    }

    private fun requestPhoneScreenCapture() {
        if (!authenticated) {
            showStatus("Connect and pair this phone before sharing its screen.")
            return
        }
        val manager = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        screenCaptureLauncher.launch(manager.createScreenCaptureIntent())
    }

    private fun startPhoneScreenCapture(resultCode: Int, data: Intent) {
        try {
            ScreenShareService.onForegroundStarted = {
                uiHandler.post { initializePhoneScreenCapture(resultCode, data) }
            }
            val serviceIntent = Intent(this, ScreenShareService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(serviceIntent)
            } else {
                startService(serviceIntent)
            }
            showStatus("Starting the Android screen-sharing service...")
        } catch (error: Exception) {
            ScreenShareService.onForegroundStarted = null
            showStatus("Could not start screen sharing: ${error.message}")
        }
    }

    private fun initializePhoneScreenCapture(resultCode: Int, data: Intent) {
        try {
            val manager = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            val projection = manager.getMediaProjection(resultCode, data)
            mediaProjection = projection
            imageThread = HandlerThread("DroidDeskScreenCapture").apply { start() }
            val handler = Handler(imageThread!!.looper)
            val metrics = android.util.DisplayMetrics()
            @Suppress("DEPRECATION")
            (getSystemService(Context.WINDOW_SERVICE) as WindowManager)
                .defaultDisplay.getRealMetrics(metrics)
            val scale = min(
                1f,
                min(1280f / metrics.widthPixels, 720f / metrics.heightPixels),
            )
            val captureWidth = (metrics.widthPixels * scale).toInt().coerceAtLeast(1)
            val captureHeight = (metrics.heightPixels * scale).toInt().coerceAtLeast(1)
            val reader = ImageReader.newInstance(
                captureWidth,
                captureHeight,
                PixelFormat.RGBA_8888,
                2,
            )
            imageReader = reader
            reader.setOnImageAvailableListener({ source ->
                val image = source.acquireLatestImage() ?: return@setOnImageAvailableListener
                try {
                    val now = SystemClock.elapsedRealtime()
                    if (now - lastScreenFrameAt < 500) return@setOnImageAvailableListener
                    val plane = image.planes[0]
                    val pixelStride = plane.pixelStride
                    val rowPadding = plane.rowStride - pixelStride * image.width
                    val paddedWidth = image.width + rowPadding / pixelStride
                    val padded = Bitmap.createBitmap(
                        paddedWidth,
                        image.height,
                        Bitmap.Config.ARGB_8888,
                    )
                    padded.copyPixelsFromBuffer(plane.buffer)
                    val bitmap = Bitmap.createBitmap(padded, 0, 0, image.width, image.height)
                    val stream = java.io.ByteArrayOutputStream()
                    bitmap.compress(Bitmap.CompressFormat.JPEG, 55, stream)
                    client.sendBinary(stream.toByteArray())
                    if (bitmap !== padded) bitmap.recycle()
                    padded.recycle()
                    lastScreenFrameAt = now
                } catch (error: Exception) {
                    runOnUiThread { showStatus("Phone screen capture failed: ${error.message}") }
                } finally {
                    image.close()
                }
            }, handler)

            projection.registerCallback(object : MediaProjection.Callback() {
                override fun onStop() {
                    runOnUiThread { stopPhoneScreenCapture() }
                }
            }, handler)
            virtualDisplay = projection.createVirtualDisplay(
                "DroidDesk",
                captureWidth,
                captureHeight,
                metrics.densityDpi,
                DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                reader.surface,
                null,
                handler,
            )
            showStatus("Phone screen is being shared with the paired Windows PC.")
        } catch (error: Exception) {
            stopPhoneScreenCapture()
            showStatus("Could not start phone screen sharing: ${error.message}")
        }
    }

    private fun stopPhoneScreenCapture() {
        ScreenShareService.onForegroundStarted = null
        virtualDisplay?.release()
        virtualDisplay = null
        imageReader?.setOnImageAvailableListener(null, null)
        imageReader?.close()
        imageReader = null
        imageThread?.quitSafely()
        imageThread = null
        mediaProjection?.stop()
        mediaProjection = null
        stopService(Intent(this, ScreenShareService::class.java))
    }

    private fun showScreenFrame(frame: ByteArray) {
        val bitmap = BitmapFactory.decodeByteArray(frame, 0, frame.size)
        if (bitmap != null) screenPreview.setImageBitmap(bitmap)
    }

    private fun showStatus(message: String) {
        if (::statusView.isInitialized) statusView.text = message
    }

    override fun onDestroy() {
        userRequestedDisconnect = true
        reconnectRunnable?.let(uiHandler::removeCallbacks)
        stopPingLoop()
        stopPhoneScreenCapture()
        client.close()
        fileExecutor.shutdownNow()
        incomingFiles.keys.toList().forEach(::abortIncomingFile)
        if (clipboardListenerRegistered) {
            clipboardManager.removePrimaryClipChangedListener(clipboardListener)
            clipboardListenerRegistered = false
        }
        super.onDestroy()
    }

    override fun onPause() {
        if (clipboardListenerRegistered) {
            clipboardManager.removePrimaryClipChangedListener(clipboardListener)
            clipboardListenerRegistered = false
        }
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        if (::clipboardManager.isInitialized && !clipboardListenerRegistered) {
            clipboardManager.addPrimaryClipChangedListener(clipboardListener)
            clipboardListenerRegistered = true
        }
        if (::statusView.isInitialized && RemoteAccessibilityService.active != null) {
            showStatus("Android Accessibility is enabled. Phone-side control consent is still required.")
        }
    }
}
