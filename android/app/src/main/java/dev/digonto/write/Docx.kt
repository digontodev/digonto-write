package dev.digonto.write

import org.w3c.dom.Element
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.util.Base64
import java.util.zip.ZipEntry
import java.util.zip.ZipInputStream
import java.util.zip.ZipOutputStream
import javax.xml.parsers.DocumentBuilderFactory

/**
 * DOCX <-> the editor's HTML. Covers what people write on a phone: headings, bold / italic / underline / strike,
 * colour, alignment, bullet and numbered lists, links, tables and pictures. Plain Kotlin (zip + XML): unit-tested.
 */
object Docx {
    private const val W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    private const val R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

    fun unzip(bytes: ByteArray): Map<String, ByteArray> {
        val out = HashMap<String, ByteArray>()
        ZipInputStream(ByteArrayInputStream(bytes)).use { z ->
            var e = z.nextEntry
            while (e != null) { if (!e.isDirectory) out[e.name] = z.readBytes(); e = z.nextEntry }
        }
        return out
    }

    private fun xml(b: ByteArray) = DocumentBuilderFactory.newInstance().apply { isNamespaceAware = true }
        .newDocumentBuilder().parse(ByteArrayInputStream(b)).documentElement

    private fun Element.kids(local: String? = null): List<Element> {
        val out = ArrayList<Element>()
        val n = childNodes
        for (i in 0 until n.length) { val c = n.item(i); if (c is Element && (local == null || c.localName == local)) out.add(c) }
        return out
    }
    private fun Element.kid(local: String) = kids(local).firstOrNull()
    private fun Element.w(a: String): String = getAttributeNS(W, a).ifEmpty { getAttribute("w:$a") }
    private fun Element.on(local: String): Boolean {
        val k = kid(local) ?: return false
        val v = k.w("val")
        return v.isEmpty() || (v != "0" && v != "false" && v != "none")
    }

    fun esc(s: String) = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;")

    // ---------------------------------------------------------------- reading
    fun toHtml(bytes: ByteArray): String {
        val files = unzip(bytes)
        val doc = files["word/document.xml"] ?: throw IllegalArgumentException("This is not a Word document (.docx).")
        val rels = HashMap<String, String>()
        files["word/_rels/document.xml.rels"]?.let { b -> xml(b).kids("Relationship").forEach { rels[it.getAttribute("Id")] = it.getAttribute("Target") } }
        val listKind = numbering(files["word/numbering.xml"])
        val styles = styleNames(files["word/styles.xml"])
        val body = xml(doc).kid("body") ?: return ""
        val sb = StringBuilder()
        var openList: String? = null
        fun closeList() { openList?.let { sb.append("</$it>") }; openList = null }
        for (el in body.kids()) {
            when (el.localName) {
                "p" -> {
                    val ppr = el.kid("pPr")
                    val num = ppr?.kid("numPr")
                    if (num != null) {
                        val numId = num.kid("numId")?.w("val") ?: ""
                        val tag = if (listKind[numId] == "bullet") "ul" else "ol"
                        if (openList != tag) { closeList(); sb.append("<$tag>"); openList = tag }
                        sb.append("<li>").append(runs(el, rels, files)).append("</li>")
                    } else {
                        closeList()
                        sb.append(paragraph(el, ppr, styles, rels, files))
                    }
                }
                "tbl" -> { closeList(); sb.append(table(el, rels, files, styles)) }
            }
        }
        closeList()
        return sb.toString()
    }

    private fun numbering(b: ByteArray?): Map<String, String> {
        b ?: return emptyMap()
        val root = xml(b)
        val abs = HashMap<String, String>()
        root.kids("abstractNum").forEach { a ->
            val fmt = a.kids("lvl").firstOrNull()?.kid("numFmt")?.w("val") ?: "decimal"
            abs[a.w("abstractNumId")] = if (fmt == "bullet") "bullet" else "number"
        }
        val out = HashMap<String, String>()
        root.kids("num").forEach { n -> out[n.w("numId")] = abs[n.kid("abstractNumId")?.w("val")] ?: "number" }
        return out
    }

    private fun styleNames(b: ByteArray?): Map<String, String> {
        b ?: return emptyMap()
        val out = HashMap<String, String>()
        xml(b).kids("style").forEach { s -> out[s.w("styleId")] = (s.kid("name")?.w("val") ?: "").lowercase() }
        return out
    }

    private fun headingLevel(styleId: String, styles: Map<String, String>): Int {
        val name = styles[styleId] ?: styleId.lowercase()
        if (name == "title") return 1
        Regex("heading ?(\\d)").find(name)?.let { return it.groupValues[1].toInt().coerceIn(1, 6) }
        Regex("^heading(\\d)$", RegexOption.IGNORE_CASE).find(styleId)?.let { return it.groupValues[1].toInt().coerceIn(1, 6) }
        return 0
    }

    private fun paragraph(p: Element, ppr: Element?, styles: Map<String, String>, rels: Map<String, String>, files: Map<String, ByteArray>): String {
        val level = ppr?.kid("pStyle")?.w("val")?.let { headingLevel(it, styles) } ?: 0
        val tag = if (level > 0) "h$level" else "p"
        val align = when (ppr?.kid("jc")?.w("val")) { "center" -> "center"; "right", "end" -> "right"; "both", "distribute" -> "justify"; else -> null }
        val inner = runs(p, rels, files)
        return "<$tag" + (align?.let { " style=\"text-align:$it\"" } ?: "") + ">" + inner.ifEmpty { "<br>" } + "</$tag>"
    }

    private fun runs(p: Element, rels: Map<String, String>, files: Map<String, ByteArray>): String {
        val sb = StringBuilder()
        for (c in p.kids()) {
            when (c.localName) {
                "r" -> sb.append(run(c, rels, files))
                "hyperlink" -> {
                    val href = rels[c.getAttributeNS(R, "id").ifEmpty { c.getAttribute("r:id") }] ?: ("#" + c.w("anchor"))
                    sb.append("<a href=\"${esc(href)}\">")
                    c.kids("r").forEach { sb.append(run(it, rels, files)) }
                    sb.append("</a>")
                }
                "ins", "smartTag", "sdt" -> c.kids("r").forEach { sb.append(run(it, rels, files)) }
            }
        }
        return sb.toString()
    }

    private fun run(r: Element, rels: Map<String, String>, files: Map<String, ByteArray>): String {
        val rpr = r.kid("rPr")
        val text = StringBuilder()
        for (c in r.kids()) {
            when (c.localName) {
                "t" -> text.append(esc(c.textContent))
                "tab" -> text.append("&emsp;")
                "br" -> text.append("<br>")
                "drawing", "pict" -> image(c, rels, files)?.let { text.append(it) }
            }
        }
        if (text.isEmpty()) return ""
        var s = text.toString()
        if (rpr != null) {
            val color = rpr.kid("color")?.w("val")?.takeIf { Regex("[0-9A-Fa-f]{6}").matches(it) && it != "000000" }
            if (color != null) s = "<span style=\"color:#$color\">$s</span>"
            if (rpr.on("strike")) s = "<s>$s</s>"
            if (rpr.kid("u") != null && rpr.kid("u")!!.w("val") != "none") s = "<u>$s</u>"
            if (rpr.on("i")) s = "<i>$s</i>"
            if (rpr.on("b")) s = "<b>$s</b>"
        }
        return s
    }

    private fun image(el: Element, rels: Map<String, String>, files: Map<String, ByteArray>): String? {
        val all = el.getElementsByTagNameNS("*", "blip")
        val blip = (if (all.length > 0) all.item(0) as Element else null) ?: return null
        val id = blip.getAttributeNS(R, "embed").ifEmpty { blip.getAttribute("r:embed") }
        val target = rels[id] ?: return null
        val path = if (target.startsWith("/")) target.drop(1) else "word/$target"
        val data = files[path] ?: return null
        val mime = when (path.substringAfterLast('.').lowercase()) { "png" -> "image/png"; "gif" -> "image/gif"; "webp" -> "image/webp"; else -> "image/jpeg" }
        return "<img src=\"data:$mime;base64,${Base64.getEncoder().encodeToString(data)}\">"
    }

    private fun table(t: Element, rels: Map<String, String>, files: Map<String, ByteArray>, styles: Map<String, String>): String {
        val sb = StringBuilder("<table>")
        for (tr in t.kids("tr")) {
            sb.append("<tr>")
            for (tc in tr.kids("tc")) {
                sb.append("<td>")
                tc.kids("p").forEachIndexed { i, p -> if (i > 0) sb.append("<br>"); sb.append(runs(p, rels, files)) }
                sb.append("</td>")
            }
            sb.append("</tr>")
        }
        return sb.append("</table>").toString()
    }

    // ---------------------------------------------------------------- writing
    private class Fmt(val b: Boolean = false, val i: Boolean = false, val u: Boolean = false, val s: Boolean = false, val color: String? = null, val href: String? = null) {
        fun with(tag: String, style: String, attrs: Map<String, String>): Fmt {
            var nb = b; var ni = i; var nu = u; var ns = s; var nc = color; var nh = href
            when (tag) { "b", "strong" -> nb = true; "i", "em" -> ni = true; "u" -> nu = true; "s", "strike", "del" -> ns = true; "a" -> nh = attrs["href"] }
            if (Regex("font-weight:\\s*(bold|[6-9]00)").containsMatchIn(style)) nb = true
            if (Regex("font-style:\\s*italic").containsMatchIn(style)) ni = true
            if (style.contains("underline")) nu = true
            if (style.contains("line-through")) ns = true
            Regex("(?<![-a-z])color:\\s*([^;]+)").find(style)?.let { nc = Html.colourHex(it.groupValues[1].trim()) ?: nc }
            if (tag == "font") attrs["color"]?.let { nc = Html.colourHex(it) ?: nc }
            return Fmt(nb, ni, nu, ns, nc, nh)
        }
    }

    private class Para(val kind: String, val align: String?) { val runs = ArrayList<Pair<Fmt, Any>>() }  // Any = String text or ByteArray image

    fun fromHtml(html: String): ByteArray {
        val blocks = ArrayList<Any>()       // Para or List<List<List<Para>>> (table)
        var cur: Para? = null
        val stack = ArrayList<Triple<String, Fmt, String?>>()   // tag, format, align
        val listStack = ArrayList<String>()
        var table: ArrayList<ArrayList<ArrayList<Para>>>? = null
        var cell: ArrayList<Para>? = null
        fun fmt() = stack.lastOrNull()?.second ?: Fmt()
        fun align() = stack.lastOrNull { it.third != null }?.third
        fun newPara(kind: String): Para {
            val p = Para(kind, align()); if (cell != null) cell!!.add(p) else blocks.add(p); cur = p; return p
        }
        fun para(): Para = cur ?: newPara("p")
        for (tok in Html.tokens(html)) {
            when (tok) {
                is Html.Text -> { val t = tok.text; if (t.isNotBlank() || (cur != null && t.isNotEmpty())) para().runs.add(fmt() to t) }
                is Html.Open -> {
                    val tag = tok.name
                    val style = tok.attrs["style"] ?: ""
                    val al = Regex("text-align:\\s*(left|center|right|justify)").find(style)?.groupValues?.get(1) ?: tok.attrs["align"]
                    when (tag) {
                        "br" -> { para().runs.add(fmt() to "\n"); continue }
                        "img" -> { Html.dataImage(tok.attrs["src"] ?: "")?.let { para().runs.add(fmt() to it) }; continue }
                        "hr" -> { cur = null; continue }
                    }
                    if (!tok.selfClosing) stack.add(Triple(tag, fmt().with(tag, style, tok.attrs), al))
                    when (tag) {
                        "p", "div", "blockquote", "pre" -> { if (cur == null || cur!!.runs.isNotEmpty() || al != null) newPara("p") }
                        "h1", "h2", "h3", "h4", "h5", "h6" -> newPara(tag)
                        "ul", "ol" -> { listStack.add(tag); cur = null }
                        "li" -> newPara(if (listStack.lastOrNull() == "ol") "ol" else "ul")
                        "table" -> { table = ArrayList(); blocks.add(table!!); cur = null }
                        "tr" -> table?.add(ArrayList())
                        "td", "th" -> { cell = ArrayList(); table?.lastOrNull()?.add(cell!!); cur = null }
                    }
                }
                is Html.Close -> {
                    val idx = stack.indexOfLast { it.first == tok.name }
                    if (idx >= 0) while (stack.size > idx) stack.removeAt(stack.size - 1)
                    when (tok.name) {
                        "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre" -> cur = null
                        "ul", "ol" -> { listStack.removeLastOrNull(); cur = null }
                        "td", "th" -> { cell = null; cur = null }
                        "table" -> { table = null; cur = null }
                    }
                }
            }
        }
        return build(blocks)
    }

    private fun build(blocks: List<Any>): ByteArray {
        val rels = ArrayList<String>()
        val media = LinkedHashMap<String, ByteArray>()
        var relId = 10
        val body = StringBuilder()
        fun runXml(f: Fmt, item: Any): String {
            val rpr = StringBuilder()
            if (f.b) rpr.append("<w:b/>"); if (f.i) rpr.append("<w:i/>"); if (f.s) rpr.append("<w:strike/>")
            if (f.color != null) rpr.append("<w:color w:val=\"${f.color}\"/>") else if (f.href != null) rpr.append("<w:color w:val=\"1F6FD1\"/>")
            if (f.u || f.href != null) rpr.append("<w:u w:val=\"single\"/>")
            val pr = if (rpr.isEmpty()) "" else "<w:rPr>$rpr</w:rPr>"
            if (item is DocImage) {
                val n = media.size + 1; val name = "image$n.${item.ext}"; media[name] = item.data
                val id = "rId${relId++}"
                rels.add("<Relationship Id=\"$id\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/image\" Target=\"media/$name\"/>")
                val maxW = 5_900_000L
                var cx = item.w * 9525L; var cy = item.h * 9525L
                if (cx > maxW) { cy = cy * maxW / cx; cx = maxW }
                return "<w:r>$pr<w:drawing><wp:inline><wp:extent cx=\"$cx\" cy=\"$cy\"/><wp:docPr id=\"$n\" name=\"Picture $n\"/>" +
                    "<a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/picture\"><pic:pic><pic:nvPicPr><pic:cNvPr id=\"$n\" name=\"$name\"/><pic:cNvPicPr/></pic:nvPicPr>" +
                    "<pic:blipFill><a:blip r:embed=\"$id\"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"$cx\" cy=\"$cy\"/></a:xfrm><a:prstGeom prst=\"rect\"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>" +
                    "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>"
            }
            val text = item as String
            return text.split('\n').mapIndexed { i, part ->
                (if (i > 0) "<w:r>$pr<w:br/></w:r>" else "") + if (part.isEmpty()) "" else "<w:r>$pr<w:t xml:space=\"preserve\">${esc(part)}</w:t></w:r>"
            }.joinToString("")
        }
        fun paraXml(p: Para): String {
            val ppr = StringBuilder()
            when (p.kind) {
                "h1", "h2", "h3", "h4", "h5", "h6" -> ppr.append("<w:pStyle w:val=\"Heading${p.kind[1]}\"/>")
                "ul" -> ppr.append("<w:pStyle w:val=\"ListParagraph\"/><w:numPr><w:ilvl w:val=\"0\"/><w:numId w:val=\"1\"/></w:numPr>")
                "ol" -> ppr.append("<w:pStyle w:val=\"ListParagraph\"/><w:numPr><w:ilvl w:val=\"0\"/><w:numId w:val=\"2\"/></w:numPr>")
            }
            when (p.align) { "center" -> ppr.append("<w:jc w:val=\"center\"/>"); "right" -> ppr.append("<w:jc w:val=\"right\"/>"); "justify" -> ppr.append("<w:jc w:val=\"both\"/>") }
            val inner = StringBuilder()
            var link: String? = null; var linkBuf = StringBuilder()
            fun flushLink() {
                if (link != null) {
                    val id = "rId${relId++}"
                    rels.add("<Relationship Id=\"$id\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink\" Target=\"${esc(link!!)}\" TargetMode=\"External\"/>")
                    inner.append("<w:hyperlink r:id=\"$id\">$linkBuf</w:hyperlink>")
                }
                link = null; linkBuf = StringBuilder()
            }
            // trim the spaces HTML layout leaves at the start / end of a paragraph
            val items = p.runs.toMutableList()
            if (items.isNotEmpty() && items.first().second is String) items[0] = items[0].first to (items[0].second as String).trimStart()
            if (items.isNotEmpty() && items.last().second is String) items[items.size - 1] = items.last().first to (items.last().second as String).trimEnd(' ', '\t', '\n')
            for ((f, item) in items) {
                val x = runXml(f, if (item is ByteArray) Html.imgInfo(item) else item)
                if (f.href != null) { if (link != f.href) { flushLink(); link = f.href }; linkBuf.append(x) } else { flushLink(); inner.append(x) }
            }
            flushLink()
            return "<w:p>" + (if (ppr.isEmpty()) "" else "<w:pPr>$ppr</w:pPr>") + inner + "</w:p>"
        }
        for (b in blocks) {
            if (b is Para) body.append(paraXml(b))
            else {
                @Suppress("UNCHECKED_CAST") val rows = b as List<List<List<Para>>>
                if (rows.isEmpty()) continue
                val cols = rows.maxOf { it.size }.coerceAtLeast(1)
                body.append("<w:tbl><w:tblPr><w:tblStyle w:val=\"TableGrid\"/><w:tblW w:w=\"5000\" w:type=\"pct\"/><w:tblBorders>")
                for (side in listOf("top", "left", "bottom", "right", "insideH", "insideV")) body.append("<w:$side w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"BFBFBF\"/>")
                body.append("</w:tblBorders></w:tblPr><w:tblGrid>")
                repeat(cols) { body.append("<w:gridCol w:w=\"${9000 / cols}\"/>") }
                body.append("</w:tblGrid>")
                for (row in rows) {
                    body.append("<w:tr>")
                    for (c in 0 until cols) {
                        val paras = row.getOrNull(c).orEmpty()
                        body.append("<w:tc><w:tcPr><w:tcW w:w=\"${9000 / cols}\" w:type=\"dxa\"/></w:tcPr>")
                        if (paras.isEmpty()) body.append("<w:p/>") else paras.forEach { body.append(paraXml(it)) }
                        body.append("</w:tc>")
                    }
                    body.append("</w:tr>")
                }
                body.append("</w:tbl><w:p/>")
            }
        }
        val ns = "xmlns:w=\"$W\" xmlns:r=\"$R\" xmlns:wp=\"http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing\" " +
            "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:pic=\"http://schemas.openxmlformats.org/drawingml/2006/picture\""
        val document = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><w:document $ns><w:body>$body" +
            "<w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/><w:pgMar w:top=\"1418\" w:right=\"1418\" w:bottom=\"1418\" w:left=\"1418\" w:header=\"709\" w:footer=\"709\" w:gutter=\"0\"/></w:sectPr></w:body></w:document>"
        val docRels = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">" +
            "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles\" Target=\"styles.xml\"/>" +
            "<Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering\" Target=\"numbering.xml\"/>" +
            rels.joinToString("") + "</Relationships>"
        val types = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">" +
            "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/>" +
            "<Default Extension=\"png\" ContentType=\"image/png\"/><Default Extension=\"jpeg\" ContentType=\"image/jpeg\"/><Default Extension=\"gif\" ContentType=\"image/gif\"/>" +
            "<Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/>" +
            "<Override PartName=\"/word/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml\"/>" +
            "<Override PartName=\"/word/numbering.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml\"/>" +
            "<Override PartName=\"/docProps/app.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.extended-properties+xml\"/></Types>"
        val rootRels = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">" +
            "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/>" +
            "<Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties\" Target=\"docProps/app.xml\"/></Relationships>"
        val app = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><Properties xmlns=\"http://schemas.openxmlformats.org/officeDocument/2006/extended-properties\"><Application>Digonto Write</Application></Properties>"
        val out = ByteArrayOutputStream()
        ZipOutputStream(out).use { z ->
            fun put(name: String, data: ByteArray) { z.putNextEntry(ZipEntry(name)); z.write(data); z.closeEntry() }
            put("[Content_Types].xml", types.toByteArray()); put("_rels/.rels", rootRels.toByteArray())
            put("word/document.xml", document.toByteArray()); put("word/_rels/document.xml.rels", docRels.toByteArray())
            put("word/styles.xml", STYLES.toByteArray()); put("word/numbering.xml", NUMBERING.toByteArray()); put("docProps/app.xml", app.toByteArray())
            media.forEach { (n, d) -> put("word/media/$n", d) }
        }
        return out.toByteArray()
    }

    private fun heading(n: Int, size: Int) = "<w:style w:type=\"paragraph\" w:styleId=\"Heading$n\"><w:name w:val=\"heading $n\"/><w:basedOn w:val=\"Normal\"/><w:next w:val=\"Normal\"/>" +
        "<w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before=\"240\" w:after=\"80\"/><w:outlineLvl w:val=\"${n - 1}\"/></w:pPr><w:rPr><w:b/><w:sz w:val=\"$size\"/></w:rPr></w:style>"

    private val STYLES = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><w:styles xmlns:w=\"$W\">" +
        "<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii=\"Calibri\" w:hAnsi=\"Calibri\" w:cs=\"Calibri\"/><w:sz w:val=\"22\"/></w:rPr></w:rPrDefault>" +
        "<w:pPrDefault><w:pPr><w:spacing w:after=\"120\" w:line=\"276\" w:lineRule=\"auto\"/></w:pPr></w:pPrDefault></w:docDefaults>" +
        "<w:style w:type=\"paragraph\" w:default=\"1\" w:styleId=\"Normal\"><w:name w:val=\"Normal\"/><w:qFormat/></w:style>" +
        heading(1, 36) + heading(2, 30) + heading(3, 26) + heading(4, 24) + heading(5, 22) + heading(6, 22) +
        "<w:style w:type=\"paragraph\" w:styleId=\"ListParagraph\"><w:name w:val=\"List Paragraph\"/><w:basedOn w:val=\"Normal\"/><w:pPr><w:spacing w:after=\"40\"/><w:ind w:left=\"720\"/></w:pPr></w:style>" +
        "<w:style w:type=\"table\" w:styleId=\"TableGrid\"><w:name w:val=\"Table Grid\"/></w:style></w:styles>"

    private val NUMBERING = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><w:numbering xmlns:w=\"$W\">" +
        "<w:abstractNum w:abstractNumId=\"0\"><w:multiLevelType w:val=\"hybridMultilevel\"/><w:lvl w:ilvl=\"0\"><w:start w:val=\"1\"/><w:numFmt w:val=\"bullet\"/><w:lvlText w:val=\"•\"/><w:lvlJc w:val=\"left\"/><w:pPr><w:ind w:left=\"720\" w:hanging=\"360\"/></w:pPr></w:lvl></w:abstractNum>" +
        "<w:abstractNum w:abstractNumId=\"1\"><w:multiLevelType w:val=\"hybridMultilevel\"/><w:lvl w:ilvl=\"0\"><w:start w:val=\"1\"/><w:numFmt w:val=\"decimal\"/><w:lvlText w:val=\"%1.\"/><w:lvlJc w:val=\"left\"/><w:pPr><w:ind w:left=\"720\" w:hanging=\"360\"/></w:pPr></w:lvl></w:abstractNum>" +
        "<w:num w:numId=\"1\"><w:abstractNumId w:val=\"0\"/></w:num><w:num w:numId=\"2\"><w:abstractNumId w:val=\"1\"/></w:num></w:numbering>"

}
