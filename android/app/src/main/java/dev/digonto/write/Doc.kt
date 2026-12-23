package dev.digonto.write

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import org.json.JSONArray
import org.json.JSONObject

/** reading and writing a document in the format its name says, plus the list of recent documents */
object Doc {
    val FORMATS = linkedMapOf(
        "docx" to "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "ddoc" to "application/octet-stream",
        "md" to "text/markdown",
        "txt" to "text/plain",
        "html" to "text/html",
    )

    fun ext(name: String) = name.substringAfterLast('.', "").lowercase()
    fun canWrite(name: String) = ext(name) in FORMATS

    fun nameOf(ctx: Context, uri: Uri): String = runCatching {
        ctx.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null }
    }.getOrNull() ?: uri.lastPathSegment?.substringAfterLast('/') ?: "Document"

    fun read(ctx: Context, uri: Uri, name: String): String {
        val bytes = ctx.contentResolver.openInputStream(uri)?.use { it.readBytes() } ?: throw IllegalStateException("Cannot open the file.")
        return when (ext(name)) {
            "docx", "docm", "dotx" -> Docx.toHtml(bytes)
            "ddoc" -> Html.fromDdoc(bytes)
            "odt", "ott" -> Html.fromOdt(bytes)
            "md", "markdown" -> Html.fromMarkdown(String(bytes))
            "html", "htm", "xhtml" -> String(bytes).let { s -> Regex("<body[^>]*>(.*)</body>", setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.IGNORE_CASE)).find(s)?.groupValues?.get(1) ?: s }
            "rtf" -> throw IllegalArgumentException("RTF files are not supported on the phone yet - save it as DOCX on the computer.")
            "doc" -> throw IllegalArgumentException("Old Word .doc files are not supported - save it as DOCX on the computer.")
            else -> Html.fromText(String(bytes))
        }
    }

    fun bytes(html: String, name: String): ByteArray = when (ext(name)) {
        "ddoc" -> Html.toDdoc(html)
        "md" -> Html.toMarkdown(html).toByteArray()
        "txt" -> Html.toText(html).toByteArray()
        "html" -> ("<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\"><title>${Docx.esc(name.substringBeforeLast('.'))}</title></head><body>\n$html\n</body></html>\n").toByteArray()
        else -> Docx.fromHtml(html)
    }

    fun write(ctx: Context, uri: Uri, name: String, html: String) {
        val data = bytes(html, name)
        ctx.contentResolver.openOutputStream(uri, "wt")?.use { it.write(data) } ?: throw IllegalStateException("Cannot write the file.")
    }

    // recent documents (Uri + name), newest first
    private fun prefs(ctx: Context) = ctx.getSharedPreferences("recent", Context.MODE_PRIVATE)

    fun recent(ctx: Context): List<Pair<Uri, String>> {
        val a = JSONArray(prefs(ctx).getString("list", "[]"))
        return (0 until a.length()).map { a.getJSONObject(it) }.map { Uri.parse(it.getString("uri")) to it.getString("name") }
    }

    fun remember(ctx: Context, uri: Uri, name: String) {
        val list = recent(ctx).filter { it.first != uri }.toMutableList()
        list.add(0, uri to name)
        val a = JSONArray()
        list.take(20).forEach { a.put(JSONObject().put("uri", it.first.toString()).put("name", it.second)) }
        prefs(ctx).edit().putString("list", a.toString()).apply()
    }

    fun forget(ctx: Context, uri: Uri) {
        val a = JSONArray()
        recent(ctx).filter { it.first != uri }.forEach { a.put(JSONObject().put("uri", it.first.toString()).put("name", it.second)) }
        prefs(ctx).edit().putString("list", a.toString()).apply()
    }
}
