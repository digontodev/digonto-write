package dev.digonto.write

import android.annotation.SuppressLint
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.print.PrintAttributes
import android.print.PrintManager
import android.util.Base64
import android.view.Gravity
import android.webkit.JavascriptInterface
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.FileProvider
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import org.json.JSONArray
import java.io.ByteArrayOutputStream
import java.io.File
import kotlin.coroutines.resume

/** the editor: a page in a WebView (contenteditable) with a formatting bar; saves in the file's own format */
class EditActivity : AppCompatActivity() {

    private lateinit var web: WebView
    private lateinit var title: TextView
    private var uri: Uri? = null
    private var name = "Untitled.docx"
    private var dirty = false
    private var ready = false
    private var pendingHtml: String? = null
    private val buttons = HashMap<String, TextView>()
    private var saveAsFormat = "docx"
    private var afterSave: (() -> Unit)? = null

    private val saveAs = registerForActivityResult(ActivityResultContracts.CreateDocument("*/*")) { u ->
        if (u == null) { afterSave = null; return@registerForActivityResult }
        runCatching { contentResolver.takePersistableUriPermission(u, Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION) }
        val n = Doc.nameOf(this, u).let { if (Doc.canWrite(it)) it else "$it.$saveAsFormat" }
        uri = u; name = n; title.text = n
        save()
    }

    private val pickImage = registerForActivityResult(ActivityResultContracts.GetContent()) { u ->
        u ?: return@registerForActivityResult
        lifecycleScope.launch {
            val src = withContext(Dispatchers.IO) { runCatching { imageData(u) }.getOrNull() }
            if (src == null) Toast.makeText(this@EditActivity, tr("Could not read the picture"), Toast.LENGTH_LONG).show()
            else js("image(${JSONArray().put(src).toString().drop(1).dropLast(1)})")
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        val bar = header(tr("Untitled"), null) { leave() }
        title = ((bar.getChildAt(1) as LinearLayout).getChildAt(0) as TextView)
        headerAction(bar, tr("Save")) { save() }
        headerAction(bar, "⋯") { more() }
        root.addView(bar)
        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.blockNetworkLoads = true          // documents can't call home
            addJavascriptInterface(Bridge(), "Dg")
            webViewClient = object : WebViewClient() {
                override fun onPageFinished(view: WebView, url: String) { ready = true; pendingHtml?.let { setHtml(it) }; pendingHtml = null }
                override fun shouldOverrideUrlLoading(view: WebView, req: android.webkit.WebResourceRequest) = true
            }
            loadUrl("file:///android_asset/editor.html")
        }
        root.addView(web, LinearLayout.LayoutParams(MATCH, 0, 1f))
        root.addView(toolbar())
        setContentView(root)
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) { override fun handleOnBackPressed() = leave() })

        val u = intent.data
        if (u != null) {
            uri = u; name = Doc.nameOf(this, u); title.text = name
            lifecycleScope.launch {
                val r = withContext(Dispatchers.IO) { runCatching { Doc.read(this@EditActivity, u, name) } }
                r.onSuccess { setHtml(it); Doc.remember(this@EditActivity, u, name) }
                 .onFailure { AlertDialog.Builder(this@EditActivity).setTitle(tr("Cannot open")).setMessage(it.message).setPositiveButton(tr("OK")) { _, _ -> finish() }.show() }
            }
        } else { title.text = tr("New document"); uri = null }
    }

    private fun setHtml(h: String) {
        if (!ready) { pendingHtml = h; return }
        web.evaluateJavascript("setHtml(${JSONArray().put(h).toString().drop(1).dropLast(1)})", null)
        dirty = false
    }

    private fun js(s: String) = web.evaluateJavascript(s, null)

    private suspend fun html(): String = suspendCancellableCoroutine { c ->
        web.evaluateJavascript("getHtml()") { v -> c.resume(runCatching { JSONArray("[$v]").getString(0) }.getOrDefault("")) }
    }

    inner class Bridge {
        @JavascriptInterface fun changed() { runOnUiThread { if (!dirty) { dirty = true; title.text = "• $name" } } }
        @JavascriptInterface fun state(s: String) {
            runOnUiThread {
                val f = s.substringBefore('|'); val block = s.substringAfter('|').lowercase()
                listOf("B", "I", "U", "S", "•", "1.").forEachIndexed { i, k -> buttons[k]?.setTextColor(if (f.getOrNull(i) == '1') Dg.ROSE else Color.WHITE) }
                listOf("H1", "H2", "H3").forEach { k -> buttons[k]?.setTextColor(if (block == k.lowercase()) Dg.ROSE else Color.WHITE) }
            }
        }
    }

    private fun toolbar(): HorizontalScrollView {
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; setPadding(dp(4), dp(2), dp(4), dp(2)) }
        fun b(label: String, bold: Boolean = false, go: () -> Unit) = TextView(this).apply {
            text = label; textSize = 16f; gravity = Gravity.CENTER; setTextColor(Color.WHITE)
            if (bold) setTypeface(typeface, android.graphics.Typeface.BOLD)
            setPadding(dp(13), dp(11), dp(13), dp(11)); setOnClickListener { go() }
        }.also { row.addView(it); buttons[label] = it }
        b("↶") { js("exec('undo')") }
        b("↷") { js("exec('redo')") }
        b("B", true) { js("exec('bold')") }
        b("I") { js("exec('italic')") }.apply { setTypeface(typeface, android.graphics.Typeface.ITALIC) }
        b("U") { js("exec('underline')") }.apply { paintFlags = paintFlags or android.graphics.Paint.UNDERLINE_TEXT_FLAG }
        b("S") { js("exec('strikeThrough')") }.apply { paintFlags = paintFlags or android.graphics.Paint.STRIKE_THRU_TEXT_FLAG }
        b("H1", true) { js("block('h1')") }
        b("H2", true) { js("block('h2')") }
        b("H3", true) { js("block('h3')") }
        b("¶") { js("block('p')") }
        b("•") { js("exec('insertUnorderedList')") }
        b("1.") { js("exec('insertOrderedList')") }
        b("⇤") { js("exec('justifyLeft')") }
        b("≡") { js("exec('justifyCenter')") }
        b("⇥") { js("exec('justifyRight')") }
        b("A") { colour() }.apply { setTextColor(Dg.ROSE) }
        b("🖼") { pickImage.launch("image/*") }
        b("🔗") { link() }
        b("▦") { tableDialog() }
        b("⌫ style") { js("exec('removeFormat')") }
        return HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            background = android.graphics.drawable.GradientDrawable(android.graphics.drawable.GradientDrawable.Orientation.TL_BR, intArrayOf(Dg.NIGHT, Dg.PLUM, Dg.WINE_FIXED))
            addView(row)
        }
    }

    private fun colour() {
        val names = arrayOf("Black", "Red", "Orange", "Green", "Blue", "Purple", "Grey")
        val hex = arrayOf("#000000", "#C0392B", "#E0662A", "#1E9E7A", "#1F6FD1", "#7B3FE4", "#808080")
        AlertDialog.Builder(this).setTitle(tr("Text colour")).setItems(names) { _, w -> js("exec('foreColor','${hex[w]}')") }.show()
    }

    private fun link() {
        val f = field("https://")
        AlertDialog.Builder(this).setTitle(tr("Link (select the text first)")).setView(FrameLayout(this).apply { setPadding(dp(20), 0, dp(20), 0); addView(f) })
            .setPositiveButton(tr("Add")) { _, _ -> js("link(${JSONArray().put(f.text.toString().trim()).toString().drop(1).dropLast(1)})") }
            .setNegativeButton(tr("Cancel"), null).show()
    }

    private fun tableDialog() {
        val sizes = arrayOf("2 × 2", "3 × 3", "4 × 3", "5 × 4")
        val rc = arrayOf(2 to 2, 3 to 3, 4 to 3, 5 to 4)
        AlertDialog.Builder(this).setTitle(tr("Table (rows × columns)")).setItems(sizes) { _, w -> js("table(${rc[w].first},${rc[w].second})") }.show()
    }

    /** a picture as a data: URL, made smaller when it is big (phones take 12-50 MP photos) */
    private fun imageData(u: Uri): String {
        val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        contentResolver.openInputStream(u)?.use { BitmapFactory.decodeStream(it, null, o) }
        var sample = 1
        while (maxOf(o.outWidth, o.outHeight) / sample > 3200) sample *= 2
        var bmp = contentResolver.openInputStream(u)?.use { BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = sample }) } ?: throw IllegalStateException()
        val long = maxOf(bmp.width, bmp.height)
        if (long > 1600) { val f = 1600f / long; bmp = Bitmap.createScaledBitmap(bmp, (bmp.width * f).toInt(), (bmp.height * f).toInt(), true) }
        val png = contentResolver.getType(u) == "image/png"
        val out = ByteArrayOutputStream()
        bmp.compress(if (png) Bitmap.CompressFormat.PNG else Bitmap.CompressFormat.JPEG, 88, out)
        return "data:image/${if (png) "png" else "jpeg"};base64," + Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)
    }

    private fun save() {
        val u = uri
        if (u == null || !Doc.canWrite(name)) { askSaveAs(); return }
        lifecycleScope.launch {
            val h = html()
            val r = withContext(Dispatchers.IO) { runCatching { Doc.write(this@EditActivity, u, name, h) } }
            r.onSuccess {
                dirty = false; title.text = name; Doc.remember(this@EditActivity, u, name)
                Toast.makeText(this@EditActivity, tr("Saved"), Toast.LENGTH_SHORT).show()
                afterSave?.invoke(); afterSave = null
            }.onFailure {
                Toast.makeText(this@EditActivity, "Could not save here (${it.message}) - choose where to save", Toast.LENGTH_LONG).show()
                askSaveAs()
            }
        }
    }

    private fun askSaveAs() {
        val labels = arrayOf("Word document (.docx)", "Digonto Write (.ddoc)", "Markdown (.md)", "Plain text (.txt)", "Web page (.html)")
        val exts = arrayOf("docx", "ddoc", "md", "txt", "html")
        AlertDialog.Builder(this).setTitle(tr("Save as")).setItems(labels) { _, w ->
            saveAsFormat = exts[w]
            saveAs.launch(name.substringBeforeLast('.').ifEmpty { "Document" }.removePrefix("New document") .ifEmpty { "Document" } + "." + exts[w])
        }.setOnCancelListener { afterSave = null }.show()
    }

    private fun more() {
        AlertDialog.Builder(this).setItems(arrayOf(tr("Save as…"), tr("Export PDF / print"), tr("Share"), tr("Word count"))) { _, w ->
            when (w) {
                0 -> askSaveAs()
                1 -> print()
                2 -> share()
                3 -> web.evaluateJavascript("words()") { v -> AlertDialog.Builder(this).setMessage("$v words").setPositiveButton(tr("OK"), null).show() }
            }
        }.show()
    }

    private fun print() {
        val pm = getSystemService(PRINT_SERVICE) as PrintManager
        val job = name.substringBeforeLast('.')
        pm.print(job, web.createPrintDocumentAdapter(job), PrintAttributes.Builder().setMediaSize(PrintAttributes.MediaSize.ISO_A4).build())
        Toast.makeText(this, tr("Choose \"Save as PDF\" as the printer to make a PDF"), Toast.LENGTH_LONG).show()
    }

    private fun share() {
        lifecycleScope.launch {
            val h = html()
            val n = if (Doc.canWrite(name)) name else name.substringBeforeLast('.') + ".docx"
            val f = withContext(Dispatchers.IO) {
                val dir = File(cacheDir, "share").apply { mkdirs(); listFiles()?.forEach { it.delete() } }
                File(dir, n).apply { writeBytes(Doc.bytes(h, n)) }
            }
            val u = FileProvider.getUriForFile(this@EditActivity, "dev.digonto.write.files", f)
            startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType(Doc.FORMATS[Doc.ext(n)] ?: "*/*")
                .putExtra(Intent.EXTRA_STREAM, u).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), "Share document"))
        }
    }

    private fun leave() {
        if (!dirty) { finish(); return }
        AlertDialog.Builder(this).setTitle(tr("Save changes?"))
            .setPositiveButton(tr("Save")) { _, _ -> afterSave = { finish() }; save() }
            .setNegativeButton(tr("Don't save")) { _, _ -> finish() }
            .setNeutralButton(tr("Cancel"), null).show()
    }
}
