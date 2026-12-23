package dev.digonto.write

import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.util.Base64
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import javax.xml.parsers.DocumentBuilderFactory

class DocImage(val data: ByteArray, val ext: String, val w: Int, val h: Int)

/** a forgiving HTML tokenizer plus the other formats: Markdown, plain text, ODT (read), .ddoc. Plain Kotlin: unit-tested. */
object Html {
    sealed class Tok
    class Text(val text: String) : Tok()
    class Open(val name: String, val attrs: Map<String, String>, val selfClosing: Boolean) : Tok()
    class Close(val name: String) : Tok()

    private val VOID = setOf("br", "img", "hr", "meta", "link", "input", "col", "source", "wbr")

    fun unescape(s: String): String = s.replace(Regex("&(#x?[0-9a-fA-F]+|[a-zA-Z]+);")) { m ->
        val e = m.groupValues[1]
        when {
            e.startsWith("#x") || e.startsWith("#X") -> e.drop(2).toIntOrNull(16)?.let { String(Character.toChars(it)) } ?: m.value
            e.startsWith("#") -> e.drop(1).toIntOrNull()?.let { String(Character.toChars(it)) } ?: m.value
            else -> when (e) { "amp" -> "&"; "lt" -> "<"; "gt" -> ">"; "quot" -> "\""; "apos" -> "'"; "nbsp" -> "\u00a0"; "emsp" -> "\t"; "ensp" -> " "; else -> m.value }
        }
    }

    fun tokens(html: String): List<Tok> {
        val out = ArrayList<Tok>()
        var i = 0
        val n = html.length
        val text = StringBuilder()
        fun flush() { if (text.isNotEmpty()) { out.add(Text(unescape(text.toString().replace(Regex("[\\r\\n\\t ]+"), " ")))); text.clear() } }
        while (i < n) {
            val c = html[i]
            if (c == '<') {
                if (html.startsWith("<!--", i)) { val e = html.indexOf("-->", i); i = if (e < 0) n else e + 3; continue }
                val e = html.indexOf('>', i)
                if (e < 0) { text.append(html.substring(i)); break }
                val raw = html.substring(i + 1, e).trim()
                i = e + 1
                if (raw.startsWith("!") || raw.startsWith("?")) continue
                flush()
                if (raw.startsWith("/")) { out.add(Close(raw.drop(1).trim().lowercase().takeWhile { !it.isWhitespace() })); continue }
                val name = raw.takeWhile { !it.isWhitespace() && it != '/' }.lowercase()
                if (name == "script" || name == "style" || name == "head" || name == "title") {
                    val endTag = html.indexOf("</$name", i, ignoreCase = true)
                    if (endTag >= 0) { i = html.indexOf('>', endTag).let { if (it < 0) n else it + 1 } }
                    continue
                }
                val attrs = HashMap<String, String>()
                Regex("([a-zA-Z_:][-a-zA-Z0-9_:.]*)\\s*(?:=\\s*(\"[^\"]*\"|'[^']*'|[^\\s\"'>]+))?").findAll(raw.drop(name.length)).forEach { m ->
                    attrs[m.groupValues[1].lowercase()] = unescape(m.groupValues[2].trim('"', '\''))
                }
                out.add(Open(name, attrs, raw.endsWith("/") || name in VOID))
            } else { text.append(c); i++ }
        }
        flush()
        return out
    }

    private val NAMED = mapOf("red" to "FF0000", "blue" to "0000FF", "green" to "008000", "black" to "000000", "white" to "FFFFFF",
        "gray" to "808080", "grey" to "808080", "orange" to "FFA500", "purple" to "800080", "yellow" to "FFFF00")

    fun colourHex(v: String): String? {
        val s = v.trim().lowercase()
        Regex("^#([0-9a-f]{6})$").find(s)?.let { return it.groupValues[1].uppercase().takeIf { h -> h != "000000" } }
        Regex("^#([0-9a-f])([0-9a-f])([0-9a-f])$").find(s)?.let { val (r, g, b) = it.destructured; return "$r$r$g$g$b$b".uppercase().takeIf { h -> h != "000000" } }
        Regex("^rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)").find(s)?.let {
            val h = "%02X%02X%02X".format(it.groupValues[1].toInt(), it.groupValues[2].toInt(), it.groupValues[3].toInt()); return h.takeIf { x -> x != "000000" }
        }
        return NAMED[s]?.takeIf { it != "000000" }
    }

    fun dataImage(src: String): ByteArray? {
        val m = Regex("^data:image/[a-z+]+;base64,(.*)$", RegexOption.DOT_MATCHES_ALL).find(src) ?: return null
        return runCatching { Base64.getDecoder().decode(m.groupValues[1].replace(Regex("\\s"), "")) }.getOrNull()
    }

    /** size and type of a picture from its first bytes (PNG, JPEG, GIF) */
    fun imgInfo(b: ByteArray): DocImage {
        fun u16(i: Int) = ((b[i].toInt() and 255) shl 8) or (b[i + 1].toInt() and 255)
        fun u32(i: Int) = (u16(i) shl 16) or u16(i + 2)
        if (b.size > 24 && b[0] == 0x89.toByte() && b[1] == 'P'.code.toByte()) return DocImage(b, "png", u32(16), u32(20))
        if (b.size > 10 && b[0] == 'G'.code.toByte() && b[1] == 'I'.code.toByte()) return DocImage(b, "gif", (b[6].toInt() and 255) or ((b[7].toInt() and 255) shl 8), (b[8].toInt() and 255) or ((b[9].toInt() and 255) shl 8))
        if (b.size > 4 && b[0] == 0xFF.toByte() && b[1] == 0xD8.toByte()) {
            var i = 2
            while (i + 9 < b.size) {
                if (b[i] != 0xFF.toByte()) { i++; continue }
                val m = b[i + 1].toInt() and 255
                if (m in 0xC0..0xCF && m != 0xC4 && m != 0xC8 && m != 0xCC) return DocImage(b, "jpeg", u16(i + 7), u16(i + 5))
                i += 2 + u16(i + 2)
            }
            return DocImage(b, "jpeg", 600, 400)
        }
        return DocImage(b, "png", 600, 400)
    }

    // ---------------------------------------------------------------- plain text and Markdown
    fun fromText(t: String) = t.replace("\r\n", "\n").split("\n").joinToString("") { "<p>" + (if (it.isEmpty()) "<br>" else Docx.esc(it)) + "</p>" }

    fun toText(html: String): String {
        val sb = StringBuilder()
        var olN = 0; val lists = ArrayList<String>()
        for (t in tokens(html)) when (t) {
            is Text -> sb.append(t.text.replace('\u00a0', ' '))
            is Open -> when (t.name) {
                "br" -> sb.append("\n")
                "ul", "ol" -> { lists.add(t.name); olN = 0 }
                "li" -> { if (sb.isNotEmpty() && !sb.endsWith("\n")) sb.append("\n"); sb.append(if (lists.lastOrNull() == "ol") "${++olN}. " else "• ") }
                "td", "th" -> if (!sb.endsWith("\n") && sb.isNotEmpty()) sb.append("\t")
            }
            is Close -> when (t.name) {
                "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "blockquote" -> sb.append("\n")
                "ul", "ol" -> lists.removeLastOrNull()
            }
        }
        return sb.toString().replace(Regex("[ \\t]+\n"), "\n").trim() + "\n"
    }

    private fun mdInline(s: String): String {
        var t = Docx.esc(s)
        t = t.replace(Regex("!\\[([^]]*)]\\(([^)]+)\\)"), "<img alt=\"$1\" src=\"$2\">")
        t = t.replace(Regex("\\[([^]]+)]\\(([^)]+)\\)"), "<a href=\"$2\">$1</a>")
        t = t.replace(Regex("\\*\\*(.+?)\\*\\*|__(.+?)__")) { "<b>" + (it.groupValues[1].ifEmpty { it.groupValues[2] }) + "</b>" }
        t = t.replace(Regex("(?<![*\\w])\\*(?!\\s)(.+?)(?<!\\s)\\*(?![*\\w])|(?<![_\\w])_(?!\\s)(.+?)(?<!\\s)_(?![_\\w])")) { "<i>" + (it.groupValues[1].ifEmpty { it.groupValues[2] }) + "</i>" }
        t = t.replace(Regex("~~(.+?)~~"), "<s>$1</s>")
        t = t.replace(Regex("`([^`]+)`"), "<code>$1</code>")
        return t
    }

    fun fromMarkdown(md: String): String {
        val sb = StringBuilder()
        var list: String? = null
        var para = StringBuilder()
        fun flushPara() { if (para.isNotEmpty()) { sb.append("<p>").append(mdInline(para.toString().trim())).append("</p>"); para = StringBuilder() } }
        fun closeList() { list?.let { sb.append("</$it>") }; list = null }
        for (line in md.replace("\r\n", "\n").lines()) {
            val h = Regex("^(#{1,6})\\s+(.*)$").find(line)
            val ul = Regex("^\\s*[-*+]\\s+(\\[[ xX]]\\s+)?(.*)$").find(line)
            val ol = Regex("^\\s*\\d+[.)]\\s+(.*)$").find(line)
            when {
                h != null -> { flushPara(); closeList(); val n = h.groupValues[1].length; sb.append("<h$n>").append(mdInline(h.groupValues[2].trimEnd('#', ' '))).append("</h$n>") }
                ul != null -> { flushPara(); if (list != "ul") { closeList(); sb.append("<ul>"); list = "ul" }; sb.append("<li>").append((ul.groupValues[1].let { if (it.isBlank()) "" else if (it.contains('x', true)) "☑ " else "☐ " }) + mdInline(ul.groupValues[2])).append("</li>") }
                ol != null -> { flushPara(); if (list != "ol") { closeList(); sb.append("<ol>"); list = "ol" }; sb.append("<li>").append(mdInline(ol.groupValues[1])).append("</li>") }
                line.isBlank() -> { flushPara(); closeList() }
                line.startsWith(">") -> { flushPara(); closeList(); sb.append("<blockquote>").append(mdInline(line.drop(1).trim())).append("</blockquote>") }
                else -> { closeList(); para.append(line).append(' ') }
            }
        }
        flushPara(); closeList()
        return sb.toString()
    }

    fun toMarkdown(html: String): String {
        val sb = StringBuilder()
        val lists = ArrayList<String>(); var olN = 0
        var href: String? = null
        for (t in tokens(html)) when (t) {
            is Text -> sb.append(t.text.replace('\u00a0', ' '))
            is Open -> when (t.name) {
                "h1", "h2", "h3", "h4", "h5", "h6" -> sb.append("#".repeat(t.name[1].digitToInt())).append(' ')
                "b", "strong" -> sb.append("**"); "i", "em" -> sb.append("*"); "s", "strike", "del" -> sb.append("~~"); "code" -> sb.append('`')
                "br" -> sb.append("  \n")
                "ul", "ol" -> { lists.add(t.name); olN = 0 }
                "li" -> sb.append(if (lists.lastOrNull() == "ol") "${++olN}. " else "- ")
                "a" -> { href = t.attrs["href"]; sb.append('[') }
                "img" -> sb.append("![](").append(if ((t.attrs["src"] ?: "").startsWith("data:")) "picture" else t.attrs["src"]).append(")")
                "blockquote" -> sb.append("> ")
            }
            is Close -> when (t.name) {
                "h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "blockquote" -> sb.append("\n\n")
                "li" -> sb.append("\n")
                "ul", "ol" -> { lists.removeLastOrNull(); sb.append("\n") }
                "b", "strong" -> sb.append("**"); "i", "em" -> sb.append("*"); "s", "strike", "del" -> sb.append("~~"); "code" -> sb.append('`')
                "a" -> { sb.append("](").append(href ?: "").append(")"); href = null }
            }
        }
        return sb.toString().replace(Regex("\n{3,}"), "\n\n").trim() + "\n"
    }

    // ---------------------------------------------------------------- ODT (read) and Digonto's .ddoc
    fun fromOdt(bytes: ByteArray): String {
        val files = Docx.unzip(bytes)
        val content = files["content.xml"] ?: throw IllegalArgumentException("This is not an OpenDocument text (.odt).")
        val root = DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }.newDocumentBuilder().parse(ByteArrayInputStream(content)).documentElement
        val bold = HashSet<String>(); val italic = HashSet<String>(); val under = HashSet<String>()
        val styles = root.getElementsByTagNameNS("*", "style")
        for (i in 0 until styles.length) {
            val st = styles.item(i) as org.w3c.dom.Element
            val name = st.getAttributeNS("*", "name").ifEmpty { st.getAttribute("style:name") }
            val tp = st.getElementsByTagNameNS("*", "text-properties").item(0) as? org.w3c.dom.Element ?: continue
            if (tp.getAttribute("fo:font-weight") == "bold") bold.add(name)
            if (tp.getAttribute("fo:font-style") == "italic") italic.add(name)
            if (tp.getAttribute("style:text-underline-style").let { it.isNotEmpty() && it != "none" }) under.add(name)
        }
        val sb = StringBuilder()
        fun inline(n: org.w3c.dom.Node) {
            val kids = n.childNodes
            for (i in 0 until kids.length) {
                val c = kids.item(i)
                if (c.nodeType == org.w3c.dom.Node.TEXT_NODE) { sb.append(Docx.esc(c.textContent)); continue }
                if (c !is org.w3c.dom.Element) continue
                when (c.localName) {
                    "span" -> {
                        val s = c.getAttribute("text:style-name")
                        val tags = listOfNotNull(if (s in bold) "b" else null, if (s in italic) "i" else null, if (s in under) "u" else null)
                        tags.forEach { sb.append("<$it>") }; inline(c); tags.reversed().forEach { sb.append("</$it>") }
                    }
                    "a" -> { sb.append("<a href=\"${Docx.esc(c.getAttribute("xlink:href"))}\">"); inline(c); sb.append("</a>") }
                    "s" -> sb.append(" ".repeat(c.getAttribute("text:c").toIntOrNull() ?: 1))
                    "tab" -> sb.append("&emsp;")
                    "line-break" -> sb.append("<br>")
                    else -> inline(c)
                }
            }
        }
        fun block(n: org.w3c.dom.Element) {
            for (c in generateSequence(n.firstChild) { it.nextSibling }.filterIsInstance<org.w3c.dom.Element>()) {
                when (c.localName) {
                    "h" -> { val l = (c.getAttribute("text:outline-level").toIntOrNull() ?: 1).coerceIn(1, 6); sb.append("<h$l>"); inline(c); sb.append("</h$l>") }
                    "p" -> { sb.append("<p>"); inline(c); sb.append("</p>") }
                    "list" -> { sb.append("<ul>"); for (li in generateSequence(c.firstChild) { it.nextSibling }.filterIsInstance<org.w3c.dom.Element>()) { sb.append("<li>"); for (p in generateSequence(li.firstChild) { it.nextSibling }.filterIsInstance<org.w3c.dom.Element>()) inline(p); sb.append("</li>") }; sb.append("</ul>") }
                    "table" -> {
                        sb.append("<table>")
                        val rows = c.getElementsByTagNameNS("*", "table-row")
                        for (r in 0 until rows.length) {
                            sb.append("<tr>")
                            val cells = (rows.item(r) as org.w3c.dom.Element).getElementsByTagNameNS("*", "table-cell")
                            for (k in 0 until cells.length) { sb.append("<td>"); inline(cells.item(k)); sb.append("</td>") }
                            sb.append("</tr>")
                        }
                        sb.append("</table>")
                    }
                    "section", "text" -> block(c)
                }
            }
        }
        val body = root.getElementsByTagNameNS("*", "text").item(0) as? org.w3c.dom.Element ?: return ""
        block(body)
        return sb.toString()
    }

    /** Digonto Write's own file: a zip with manifest.json + document.docx */
    fun fromDdoc(bytes: ByteArray): String {
        val f = Docx.unzip(bytes)
        if (!String(f["manifest.json"] ?: ByteArray(0)).contains("digonto-write")) throw IllegalArgumentException("This is not a Digonto Write document.")
        return Docx.toHtml(f["document.docx"] ?: throw IllegalArgumentException("The document is empty."))
    }

    fun toDdoc(html: String): ByteArray {
        val out = ByteArrayOutputStream()
        ZipOutputStream(out).use { z ->
            z.putNextEntry(ZipEntry("manifest.json")); z.write("{\"app\": \"digonto-write\", \"format\": 1, \"content\": \"document.docx\"}".toByteArray()); z.closeEntry()
            z.putNextEntry(ZipEntry("document.docx")); z.write(Docx.fromHtml(html)); z.closeEntry()
        }
        return out.toByteArray()
    }

}
