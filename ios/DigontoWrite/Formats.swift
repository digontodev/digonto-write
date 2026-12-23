import Foundation
import ZIPFoundation

// The same document conversions as the Android app (Docx.kt / Html.kt): DOCX <-> the editor's HTML, plus ODT (read),
// Markdown, plain text and Digonto's own .ddoc.

enum Zip {
    static func read(_ data: Data) throws -> [String: Data] {
        let a = try Archive(data: data, accessMode: .read)
        var out: [String: Data] = [:]
        for e in a where e.type == .file {
            var d = Data()
            _ = try a.extract(e) { d.append($0) }
            out[e.path] = d
        }
        return out
    }

    static func write(_ files: [(String, Data)]) throws -> Data {
        let a = try Archive(data: Data(), accessMode: .create)
        for (name, d) in files {
            try a.addEntry(with: name, type: .file, uncompressedSize: Int64(d.count), compressionMethod: .deflate) { pos, size in
                d.subdata(in: Int(pos)..<Int(pos) + size)
            }
        }
        return a.data ?? Data()
    }
}

/// a tiny XML tree (iOS has no XMLDocument)
final class XNode {
    let name: String            // local name, without the prefix
    var attrs: [String: String] = [:]   // keys without the prefix
    var kids: [XNode] = []
    var text = ""
    init(_ n: String) { name = n }
    func kid(_ n: String) -> XNode? { kids.first { $0.name == n } }
    func all(_ n: String) -> [XNode] { kids.filter { $0.name == n } }
    func deep(_ n: String) -> [XNode] { var o: [XNode] = []; for k in kids { if k.name == n { o.append(k) }; o += k.deep(n) }; return o }
    var allText: String { name == "t" || name == "#text" ? text : kids.map(\.allText).joined() }
    func on(_ n: String) -> Bool {
        guard let k = kid(n) else { return false }
        let v = k.attrs["val"] ?? ""
        return v.isEmpty || !(v == "0" || v == "false" || v == "none")
    }

    static func parse(_ d: Data) -> XNode? {
        let p = XMLParser(data: d)
        let b = Builder()
        p.delegate = b
        p.shouldProcessNamespaces = false
        guard p.parse() else { return nil }
        return b.root
    }

    private final class Builder: NSObject, XMLParserDelegate {
        var root: XNode?
        var stack: [XNode] = []
        private func local(_ s: String) -> String { s.split(separator: ":").last.map(String.init) ?? s }
        func parser(_ p: XMLParser, didStartElement e: String, namespaceURI: String?, qualifiedName: String?, attributes a: [String: String]) {
            let n = XNode(local(e))
            for (k, v) in a { n.attrs[local(k)] = v; n.attrs[k] = v }
            stack.last?.kids.append(n)
            if root == nil { root = n }
            stack.append(n)
        }
        func parser(_ p: XMLParser, didEndElement e: String, namespaceURI: String?, qualifiedName: String?) { stack.removeLast() }
        func parser(_ p: XMLParser, foundCharacters s: String) {
            guard let top = stack.last else { return }
            if top.name == "t" { top.text += s } else { let t = XNode("#text"); t.text = s; top.kids.append(t) }
        }
    }
}

func esc(_ s: String) -> String {
    s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;").replacingOccurrences(of: ">", with: "&gt;").replacingOccurrences(of: "\"", with: "&quot;")
}

enum Docx {
    // ---------------------------------------------------------------- reading
    static func toHtml(_ data: Data) throws -> String {
        let f = try Zip.read(data)
        guard let doc = f["word/document.xml"], let root = XNode.parse(doc) else { throw NSError(domain: "Write", code: 1, userInfo: [NSLocalizedDescriptionKey: "This is not a Word document (.docx)."]) }
        var rels: [String: String] = [:]
        if let r = f["word/_rels/document.xml.rels"].flatMap(XNode.parse) { for x in r.all("Relationship") { rels[x.attrs["Id"] ?? ""] = x.attrs["Target"] ?? "" } }
        var kinds: [String: String] = [:]
        if let n = f["word/numbering.xml"].flatMap(XNode.parse) {
            var abs: [String: String] = [:]
            for a in n.all("abstractNum") { abs[a.attrs["abstractNumId"] ?? ""] = a.all("lvl").first?.kid("numFmt")?.attrs["val"] == "bullet" ? "bullet" : "number" }
            for x in n.all("num") { kinds[x.attrs["numId"] ?? ""] = abs[x.kid("abstractNumId")?.attrs["val"] ?? ""] ?? "number" }
        }
        var styles: [String: String] = [:]
        if let s = f["word/styles.xml"].flatMap(XNode.parse) { for x in s.all("style") { styles[x.attrs["styleId"] ?? ""] = (x.kid("name")?.attrs["val"] ?? "").lowercased() } }
        guard let body = root.kid("body") else { return "" }
        var out = ""
        var open: String?
        func close() { if let o = open { out += "</\(o)>" }; open = nil }
        for el in body.kids {
            switch el.name {
            case "p":
                let ppr = el.kid("pPr")
                if let num = ppr?.kid("numPr") {
                    let tag = kinds[num.kid("numId")?.attrs["val"] ?? ""] == "bullet" ? "ul" : "ol"
                    if open != tag { close(); out += "<\(tag)>"; open = tag }
                    out += "<li>" + runs(el, rels, f) + "</li>"
                } else { close(); out += paragraph(el, ppr, styles, rels, f) }
            case "tbl": close(); out += table(el, rels, f)
            default: break
            }
        }
        close()
        return out
    }

    private static func level(_ id: String, _ styles: [String: String]) -> Int {
        let name = styles[id] ?? id.lowercased()
        if name == "title" { return 1 }
        if let m = name.range(of: #"heading ?(\d)"#, options: .regularExpression) { return min(6, max(1, Int(name[m].filter(\.isNumber)) ?? 0)) }
        if id.lowercased().hasPrefix("heading"), let n = Int(id.dropFirst(7)) { return min(6, max(1, n)) }
        return 0
    }

    private static func paragraph(_ p: XNode, _ ppr: XNode?, _ styles: [String: String], _ rels: [String: String], _ f: [String: Data]) -> String {
        let lv = ppr?.kid("pStyle").map { level($0.attrs["val"] ?? "", styles) } ?? 0
        let tag = lv > 0 ? "h\(lv)" : "p"
        let align: String? = { switch ppr?.kid("jc")?.attrs["val"] { case "center": return "center"; case "right", "end": return "right"; case "both", "distribute": return "justify"; default: return nil } }()
        let inner = runs(p, rels, f)
        return "<\(tag)" + (align.map { " style=\"text-align:\($0)\"" } ?? "") + ">" + (inner.isEmpty ? "<br>" : inner) + "</\(tag)>"
    }

    private static func runs(_ p: XNode, _ rels: [String: String], _ f: [String: Data]) -> String {
        var s = ""
        for c in p.kids {
            switch c.name {
            case "r": s += run(c, rels, f)
            case "hyperlink":
                let href = rels[c.attrs["id"] ?? ""] ?? "#" + (c.attrs["anchor"] ?? "")
                s += "<a href=\"\(esc(href))\">" + c.all("r").map { run($0, rels, f) }.joined() + "</a>"
            case "ins", "smartTag", "sdt": s += c.all("r").map { run($0, rels, f) }.joined()
            default: break
            }
        }
        return s
    }

    private static func run(_ r: XNode, _ rels: [String: String], _ f: [String: Data]) -> String {
        var t = ""
        for c in r.kids {
            switch c.name {
            case "t": t += esc(c.text)
            case "tab": t += "&emsp;"
            case "br": t += "<br>"
            case "drawing", "pict": if let img = image(c, rels, f) { t += img }
            default: break
            }
        }
        if t.isEmpty { return "" }
        if let rpr = r.kid("rPr") {
            if let col = rpr.kid("color")?.attrs["val"], col.count == 6, col.range(of: "^[0-9A-Fa-f]{6}$", options: .regularExpression) != nil, col != "000000" { t = "<span style=\"color:#\(col)\">\(t)</span>" }
            if rpr.on("strike") { t = "<s>\(t)</s>" }
            if let u = rpr.kid("u"), u.attrs["val"] != "none" { t = "<u>\(t)</u>" }
            if rpr.on("i") { t = "<i>\(t)</i>" }
            if rpr.on("b") { t = "<b>\(t)</b>" }
        }
        return t
    }

    private static func image(_ el: XNode, _ rels: [String: String], _ f: [String: Data]) -> String? {
        guard let blip = el.deep("blip").first, let target = rels[blip.attrs["embed"] ?? ""] else { return nil }
        let path = target.hasPrefix("/") ? String(target.dropFirst()) : "word/" + target
        guard let d = f[path] else { return nil }
        let ext = (path as NSString).pathExtension.lowercased()
        let mime = ext == "png" ? "image/png" : ext == "gif" ? "image/gif" : "image/jpeg"
        return "<img src=\"data:\(mime);base64,\(d.base64EncodedString())\">"
    }

    private static func table(_ t: XNode, _ rels: [String: String], _ f: [String: Data]) -> String {
        var out = "<table>"
        for tr in t.all("tr") {
            out += "<tr>"
            for tc in tr.all("tc") {
                let cell: [String] = tc.all("p").map { runs($0, rels, f) }
                out += "<td>" + cell.joined(separator: "<br>") + "</td>"
            }
            out += "</tr>"
        }
        return out + "</table>"
    }

    // ---------------------------------------------------------------- writing
    struct Fmt: Equatable {
        var b = false, i = false, u = false, s = false
        var color: String?
        var href: String?
        func with(_ tag: String, _ style: String, _ attrs: [String: String]) -> Fmt {
            var n = self
            switch tag { case "b", "strong": n.b = true; case "i", "em": n.i = true; case "u": n.u = true; case "s", "strike", "del": n.s = true; case "a": n.href = attrs["href"]; default: break }
            if style.range(of: #"font-weight:\s*(bold|[6-9]00)"#, options: .regularExpression) != nil { n.b = true }
            if style.range(of: #"font-style:\s*italic"#, options: .regularExpression) != nil { n.i = true }
            if style.contains("underline") { n.u = true }
            if style.contains("line-through") { n.s = true }
            if let r = style.range(of: #"(?<![-a-z])color:\s*[^;]+"#, options: .regularExpression) {
                let v = style[r].split(separator: ":", maxSplits: 1).last.map { String($0).trimmingCharacters(in: .whitespaces) } ?? ""
                n.color = Html.colourHex(v) ?? n.color
            }
            if tag == "font", let c = attrs["color"] { n.color = Html.colourHex(c) ?? n.color }
            return n
        }
    }

    enum Item { case text(String), image(Data) }
    final class Para { let kind: String; let align: String?; var runs: [(Fmt, Item)] = []; init(_ k: String, _ a: String?) { kind = k; align = a } }
    enum Block { case para(Para), table(TableB) }
    final class TableB { var rows: [[[Para]]] = [] }

    static func fromHtml(_ html: String) throws -> Data {
        var blocks: [Block] = []
        var cur: Para?
        var stack: [(String, Fmt, String?)] = []
        var lists: [String] = []
        var table: TableB?
        var cell: Int? = nil    // marker: inside a cell
        func fmt() -> Fmt { stack.last?.1 ?? Fmt() }
        func align() -> String? { stack.last(where: { $0.2 != nil })?.2 }
        func newPara(_ k: String) -> Para {
            let p = Para(k, align())
            if cell != nil, let t = table, !t.rows.isEmpty, !t.rows[t.rows.count - 1].isEmpty { t.rows[t.rows.count - 1][t.rows[t.rows.count - 1].count - 1].append(p) }
            else { blocks.append(.para(p)) }
            cur = p; return p
        }
        func para() -> Para { cur ?? newPara("p") }
        for tok in Html.tokens(html) {
            switch tok {
            case .text(let t):
                if !t.trimmingCharacters(in: .whitespaces).isEmpty || (cur != nil && !t.isEmpty) { para().runs.append((fmt(), .text(t))) }
            case .open(let tag, let attrs, let selfClosing):
                let style = attrs["style"] ?? ""
                var al: String? = attrs["align"]
                if let r = style.range(of: #"text-align:\s*(left|center|right|justify)"#, options: .regularExpression) { al = String(style[r].split(separator: ":").last!).trimmingCharacters(in: .whitespaces) }
                if tag == "br" { para().runs.append((fmt(), .text("\n"))); continue }
                if tag == "img" { if let d = Html.dataImage(attrs["src"] ?? "") { para().runs.append((fmt(), .image(d))) }; continue }
                if tag == "hr" { cur = nil; continue }
                if !selfClosing { stack.append((tag, fmt().with(tag, style, attrs), al)) }
                switch tag {
                case "p", "div", "blockquote", "pre": if cur == nil || !(cur!.runs.isEmpty) || al != nil { _ = newPara("p") }
                case "h1", "h2", "h3", "h4", "h5", "h6": _ = newPara(tag)
                case "ul", "ol": lists.append(tag); cur = nil
                case "li": _ = newPara(lists.last == "ol" ? "ol" : "ul")
                case "table": let t = TableB(); table = t; blocks.append(.table(t)); cur = nil
                case "tr": table?.rows.append([])
                case "td", "th": if let t = table, !t.rows.isEmpty { t.rows[t.rows.count - 1].append([]) }; cell = 1; cur = nil
                default: break
                }
            case .close(let tag):
                if let i = stack.lastIndex(where: { $0.0 == tag }) { stack.removeSubrange(i...) }
                switch tag {
                case "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre": cur = nil
                case "ul", "ol": _ = lists.popLast(); cur = nil
                case "td", "th": cell = nil; cur = nil
                case "table": table = nil; cur = nil
                default: break
                }
            }
        }
        return try build(blocks)
    }

    private static func build(_ blocks: [Block]) throws -> Data {
        var rels: [String] = []
        var media: [(String, Data)] = []
        var relId = 10
        var body = ""
        func runXml(_ f: Fmt, _ item: Item) -> String {
            var rpr = ""
            if f.b { rpr += "<w:b/>" }; if f.i { rpr += "<w:i/>" }; if f.s { rpr += "<w:strike/>" }
            if let c = f.color { rpr += "<w:color w:val=\"\(c)\"/>" } else if f.href != nil { rpr += "<w:color w:val=\"1F6FD1\"/>" }
            if f.u || f.href != nil { rpr += "<w:u w:val=\"single\"/>" }
            let pr = rpr.isEmpty ? "" : "<w:rPr>\(rpr)</w:rPr>"
            switch item {
            case .image(let d):
                let info = Html.imgInfo(d)
                let n = media.count + 1; let name = "image\(n).\(info.ext)"; media.append((name, d))
                let id = "rId\(relId)"; relId += 1
                rels.append("<Relationship Id=\"\(id)\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/image\" Target=\"media/\(name)\"/>")
                var cx = Int64(info.w) * 9525, cy = Int64(info.h) * 9525
                let maxW: Int64 = 5_900_000
                if cx > maxW { cy = cy * maxW / cx; cx = maxW }
                return "<w:r>\(pr)<w:drawing><wp:inline><wp:extent cx=\"\(cx)\" cy=\"\(cy)\"/><wp:docPr id=\"\(n)\" name=\"Picture \(n)\"/><a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/picture\"><pic:pic><pic:nvPicPr><pic:cNvPr id=\"\(n)\" name=\"\(name)\"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed=\"\(id)\"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"\(cx)\" cy=\"\(cy)\"/></a:xfrm><a:prstGeom prst=\"rect\"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>"
            case .text(let t):
                return t.components(separatedBy: "\n").enumerated().map { i, part in
                    (i > 0 ? "<w:r>\(pr)<w:br/></w:r>" : "") + (part.isEmpty ? "" : "<w:r>\(pr)<w:t xml:space=\"preserve\">\(esc(part))</w:t></w:r>")
                }.joined()
            }
        }
        func paraXml(_ p: Para) -> String {
            var ppr = ""
            switch p.kind {
            case "h1", "h2", "h3", "h4", "h5", "h6": ppr += "<w:pStyle w:val=\"Heading\(p.kind.last!)\"/>"
            case "ul": ppr += "<w:pStyle w:val=\"ListParagraph\"/><w:numPr><w:ilvl w:val=\"0\"/><w:numId w:val=\"1\"/></w:numPr>"
            case "ol": ppr += "<w:pStyle w:val=\"ListParagraph\"/><w:numPr><w:ilvl w:val=\"0\"/><w:numId w:val=\"2\"/></w:numPr>"
            default: break
            }
            switch p.align { case "center": ppr += "<w:jc w:val=\"center\"/>"; case "right": ppr += "<w:jc w:val=\"right\"/>"; case "justify": ppr += "<w:jc w:val=\"both\"/>"; default: break }
            var items = p.runs
            if case .text(let t)? = items.first?.1 { items[0].1 = .text(String(t.drop(while: { $0 == " " }))) }
            if case .text(let t)? = items.last?.1 { var s = t; while let c = s.last, c == " " || c == "\n" || c == "\t" { s.removeLast() }; items[items.count - 1].1 = .text(s) }
            var inner = "", link: String?, linkBuf = ""
            func flush() {
                if let l = link {
                    let id = "rId\(relId)"; relId += 1
                    rels.append("<Relationship Id=\"\(id)\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink\" Target=\"\(esc(l))\" TargetMode=\"External\"/>")
                    inner += "<w:hyperlink r:id=\"\(id)\">\(linkBuf)</w:hyperlink>"
                }
                link = nil; linkBuf = ""
            }
            for (f, it) in items {
                let x = runXml(f, it)
                if let h = f.href { if link != h { flush(); link = h }; linkBuf += x } else { flush(); inner += x }
            }
            flush()
            return "<w:p>" + (ppr.isEmpty ? "" : "<w:pPr>\(ppr)</w:pPr>") + inner + "</w:p>"
        }
        for b in blocks {
            switch b {
            case .para(let p): body += paraXml(p)
            case .table(let t):
                guard !t.rows.isEmpty else { continue }
                let cols = max(1, t.rows.map(\.count).max() ?? 1)
                body += "<w:tbl><w:tblPr><w:tblStyle w:val=\"TableGrid\"/><w:tblW w:w=\"5000\" w:type=\"pct\"/><w:tblBorders>"
                for side in ["top", "left", "bottom", "right", "insideH", "insideV"] { body += "<w:\(side) w:val=\"single\" w:sz=\"4\" w:space=\"0\" w:color=\"BFBFBF\"/>" }
                body += "</w:tblBorders></w:tblPr><w:tblGrid>" + String(repeating: "<w:gridCol w:w=\"\(9000 / cols)\"/>", count: cols) + "</w:tblGrid>"
                for row in t.rows {
                    body += "<w:tr>"
                    for c in 0..<cols {
                        let paras = c < row.count ? row[c] : []
                        body += "<w:tc><w:tcPr><w:tcW w:w=\"\(9000 / cols)\" w:type=\"dxa\"/></w:tcPr>" + (paras.isEmpty ? "<w:p/>" : paras.map(paraXml).joined()) + "</w:tc>"
                    }
                    body += "</w:tr>"
                }
                body += "</w:tbl><w:p/>"
            }
        }
        let W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main", R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        let ns = "xmlns:w=\"\(W)\" xmlns:r=\"\(R)\" xmlns:wp=\"http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing\" xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:pic=\"http://schemas.openxmlformats.org/drawingml/2006/picture\""
        let head = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
        let document = head + "<w:document \(ns)><w:body>\(body)<w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/><w:pgMar w:top=\"1418\" w:right=\"1418\" w:bottom=\"1418\" w:left=\"1418\" w:header=\"709\" w:footer=\"709\" w:gutter=\"0\"/></w:sectPr></w:body></w:document>"
        let docRels = head + "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"><Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles\" Target=\"styles.xml\"/><Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering\" Target=\"numbering.xml\"/>" + rels.joined() + "</Relationships>"
        let types = head + "<Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\"><Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/><Default Extension=\"png\" ContentType=\"image/png\"/><Default Extension=\"jpeg\" ContentType=\"image/jpeg\"/><Default Extension=\"gif\" ContentType=\"image/gif\"/><Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/><Override PartName=\"/word/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml\"/><Override PartName=\"/word/numbering.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml\"/></Types>"
        let rootRels = head + "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\"><Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/></Relationships>"
        func heading(_ n: Int, _ size: Int) -> String { "<w:style w:type=\"paragraph\" w:styleId=\"Heading\(n)\"><w:name w:val=\"heading \(n)\"/><w:basedOn w:val=\"Normal\"/><w:next w:val=\"Normal\"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before=\"240\" w:after=\"80\"/><w:outlineLvl w:val=\"\(n - 1)\"/></w:pPr><w:rPr><w:b/><w:sz w:val=\"\(size)\"/></w:rPr></w:style>" }
        let stylesXml = head + "<w:styles xmlns:w=\"\(W)\"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii=\"Calibri\" w:hAnsi=\"Calibri\" w:cs=\"Calibri\"/><w:sz w:val=\"22\"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after=\"120\" w:line=\"276\" w:lineRule=\"auto\"/></w:pPr></w:pPrDefault></w:docDefaults><w:style w:type=\"paragraph\" w:default=\"1\" w:styleId=\"Normal\"><w:name w:val=\"Normal\"/><w:qFormat/></w:style>" + heading(1, 36) + heading(2, 30) + heading(3, 26) + heading(4, 24) + heading(5, 22) + heading(6, 22) + "<w:style w:type=\"paragraph\" w:styleId=\"ListParagraph\"><w:name w:val=\"List Paragraph\"/><w:basedOn w:val=\"Normal\"/><w:pPr><w:spacing w:after=\"40\"/><w:ind w:left=\"720\"/></w:pPr></w:style><w:style w:type=\"table\" w:styleId=\"TableGrid\"><w:name w:val=\"Table Grid\"/></w:style></w:styles>"
        let numbering = head + "<w:numbering xmlns:w=\"\(W)\"><w:abstractNum w:abstractNumId=\"0\"><w:multiLevelType w:val=\"hybridMultilevel\"/><w:lvl w:ilvl=\"0\"><w:start w:val=\"1\"/><w:numFmt w:val=\"bullet\"/><w:lvlText w:val=\"•\"/><w:lvlJc w:val=\"left\"/><w:pPr><w:ind w:left=\"720\" w:hanging=\"360\"/></w:pPr></w:lvl></w:abstractNum><w:abstractNum w:abstractNumId=\"1\"><w:multiLevelType w:val=\"hybridMultilevel\"/><w:lvl w:ilvl=\"0\"><w:start w:val=\"1\"/><w:numFmt w:val=\"decimal\"/><w:lvlText w:val=\"%1.\"/><w:lvlJc w:val=\"left\"/><w:pPr><w:ind w:left=\"720\" w:hanging=\"360\"/></w:pPr></w:lvl></w:abstractNum><w:num w:numId=\"1\"><w:abstractNumId w:val=\"0\"/></w:num><w:num w:numId=\"2\"><w:abstractNumId w:val=\"1\"/></w:num></w:numbering>"
        var files: [(String, Data)] = [("[Content_Types].xml", Data(types.utf8)), ("_rels/.rels", Data(rootRels.utf8)), ("word/document.xml", Data(document.utf8)),
                                       ("word/_rels/document.xml.rels", Data(docRels.utf8)), ("word/styles.xml", Data(stylesXml.utf8)), ("word/numbering.xml", Data(numbering.utf8))]
        files += media.map { ("word/media/\($0.0)", $0.1) }
        return try Zip.write(files)
    }
}

enum Tok { case text(String), open(String, [String: String], Bool), close(String) }

enum Html {
    static let void: Set<String> = ["br", "img", "hr", "meta", "link", "input", "col", "source", "wbr"]

    static func unescape(_ s: String) -> String {
        var out = ""
        var i = s.startIndex
        while i < s.endIndex {
            if s[i] == "&", let semi = s[i...].firstIndex(of: ";"), s.distance(from: i, to: semi) < 10 {
                let e = String(s[s.index(after: i)..<semi])
                var rep: String?
                if e.hasPrefix("#x") || e.hasPrefix("#X") { rep = UInt32(e.dropFirst(2), radix: 16).flatMap(Unicode.Scalar.init).map { String(Character($0)) } }
                else if e.hasPrefix("#") { rep = UInt32(e.dropFirst()).flatMap(Unicode.Scalar.init).map { String(Character($0)) } }
                else { rep = ["amp": "&", "lt": "<", "gt": ">", "quot": "\"", "apos": "'", "nbsp": "\u{a0}", "emsp": "\t", "ensp": " "][e] }
                if let r = rep { out += r; i = s.index(after: semi); continue }
            }
            out.append(s[i]); i = s.index(after: i)
        }
        return out
    }

    static func tokens(_ html: String) -> [Tok] {
        var out: [Tok] = []
        var text = ""
        func flush() {
            if !text.isEmpty { out.append(.text(unescape(text.replacingOccurrences(of: #"[\r\n\t ]+"#, with: " ", options: .regularExpression)))); text = "" }
        }
        var i = html.startIndex
        while i < html.endIndex {
            if html[i] == "<" {
                if html[i...].hasPrefix("<!--") { if let e = html[i...].range(of: "-->") { i = e.upperBound } else { i = html.endIndex }; continue }
                guard let e = html[i...].firstIndex(of: ">") else { text += html[i...]; break }
                let raw = html[html.index(after: i)..<e].trimmingCharacters(in: .whitespaces)
                i = html.index(after: e)
                if raw.hasPrefix("!") || raw.hasPrefix("?") { continue }
                flush()
                if raw.hasPrefix("/") { out.append(.close(String(raw.dropFirst().trimmingCharacters(in: .whitespaces).lowercased().prefix { !$0.isWhitespace }))); continue }
                let name = String(raw.prefix { !$0.isWhitespace && $0 != "/" }).lowercased()
                if ["script", "style", "head", "title"].contains(name) {
                    if let end = html[i...].range(of: "</\(name)", options: .caseInsensitive), let gt = html[end.upperBound...].firstIndex(of: ">") { i = html.index(after: gt) }
                    continue
                }
                var attrs: [String: String] = [:]
                let rest = String(raw.dropFirst(name.count))
                let rx = try! NSRegularExpression(pattern: #"([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*(?:=\s*("[^"]*"|'[^']*'|[^\s"'>]+))?"#)
                for m in rx.matches(in: rest, range: NSRange(rest.startIndex..., in: rest)) {
                    let k = Range(m.range(at: 1), in: rest).map { String(rest[$0]).lowercased() } ?? ""
                    let v = Range(m.range(at: 2), in: rest).map { String(rest[$0]).trimmingCharacters(in: CharacterSet(charactersIn: "\"'")) } ?? ""
                    attrs[k] = unescape(v)
                }
                out.append(.open(name, attrs, raw.hasSuffix("/") || void.contains(name)))
            } else { text.append(html[i]); i = html.index(after: i) }
        }
        flush()
        return out
    }

    static func colourHex(_ v: String) -> String? {
        let s = v.trimmingCharacters(in: .whitespaces).lowercased()
        var h: String?
        if s.range(of: "^#[0-9a-f]{6}$", options: .regularExpression) != nil { h = String(s.dropFirst()).uppercased() }
        else if s.range(of: "^#[0-9a-f]{3}$", options: .regularExpression) != nil { h = s.dropFirst().map { "\($0)\($0)" }.joined().uppercased() }
        else if s.hasPrefix("rgb") {
            let n = s.components(separatedBy: CharacterSet.decimalDigits.inverted).compactMap { Int($0) }
            if n.count >= 3 { h = String(format: "%02X%02X%02X", n[0], n[1], n[2]) }
        } else { h = ["red": "FF0000", "blue": "0000FF", "green": "008000", "gray": "808080", "grey": "808080", "orange": "FFA500", "purple": "800080"][s] }
        return h == "000000" ? nil : h
    }

    static func dataImage(_ src: String) -> Data? {
        guard src.hasPrefix("data:image/"), let comma = src.firstIndex(of: ",") else { return nil }
        return Data(base64Encoded: String(src[src.index(after: comma)...]), options: .ignoreUnknownCharacters)
    }

    static func imgInfo(_ b: Data) -> (ext: String, w: Int, h: Int) {
        let u = [UInt8](b)
        func u16(_ i: Int) -> Int { Int(u[i]) << 8 | Int(u[i + 1]) }
        if u.count > 24, u[0] == 0x89, u[1] == 0x50 { return ("png", u16(16) << 16 | u16(18), u16(20) << 16 | u16(22)) }
        if u.count > 10, u[0] == 0x47 { return ("gif", Int(u[6]) | Int(u[7]) << 8, Int(u[8]) | Int(u[9]) << 8) }
        if u.count > 4, u[0] == 0xFF, u[1] == 0xD8 {
            var i = 2
            while i + 9 < u.count {
                if u[i] != 0xFF { i += 1; continue }
                let m = Int(u[i + 1])
                if (0xC0...0xCF).contains(m), m != 0xC4, m != 0xC8, m != 0xCC { return ("jpeg", u16(i + 7), u16(i + 5)) }
                i += 2 + u16(i + 2)
            }
        }
        return ("png", 600, 400)
    }

    // ---------------------------------------------------------------- text, Markdown, ODT, .ddoc
    static func fromText(_ t: String) -> String {
        t.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n").map { "<p>" + ($0.isEmpty ? "<br>" : esc($0)) + "</p>" }.joined()
    }

    static func toText(_ html: String) -> String {
        var s = ""; var lists: [String] = []; var n = 0
        for t in tokens(html) {
            switch t {
            case .text(let x): s += x.replacingOccurrences(of: "\u{a0}", with: " ")
            case .open(let tag, _, _):
                switch tag {
                case "br": s += "\n"
                case "ul", "ol": lists.append(tag); n = 0
                case "li": if !s.isEmpty && !s.hasSuffix("\n") { s += "\n" }; n += 1; s += lists.last == "ol" ? "\(n). " : "• "
                default: break
                }
            case .close(let tag):
                if ["p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "blockquote"].contains(tag) { s += "\n" }
                if tag == "ul" || tag == "ol" { _ = lists.popLast() }
            }
        }
        return s.replacingOccurrences(of: #"[ \t]+\n"#, with: "\n", options: .regularExpression).trimmingCharacters(in: .whitespacesAndNewlines) + "\n"
    }

    private static func mdInline(_ s: String) -> String {
        var t = esc(s)
        let rules: [(String, String)] = [(#"!\[([^\]]*)\]\(([^)]+)\)"#, "<img alt=\"$1\" src=\"$2\">"), (#"\[([^\]]+)\]\(([^)]+)\)"#, "<a href=\"$2\">$1</a>"),
            (#"\*\*(.+?)\*\*"#, "<b>$1</b>"), (#"__(.+?)__"#, "<b>$1</b>"), (#"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])"#, "<i>$1</i>"),
            (#"~~(.+?)~~"#, "<s>$1</s>"), (#"`([^`]+)`"#, "<code>$1</code>")]
        for (p, r) in rules { t = t.replacingOccurrences(of: p, with: r, options: .regularExpression) }
        return t
    }

    static func fromMarkdown(_ md: String) -> String {
        var out = ""; var list: String?; var para = ""
        func flushP() { if !para.isEmpty { out += "<p>" + mdInline(para.trimmingCharacters(in: .whitespaces)) + "</p>"; para = "" } }
        func closeL() { if let l = list { out += "</\(l)>" }; list = nil }
        for line in md.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n") {
            if let r = line.range(of: #"^#{1,6}\s+"#, options: .regularExpression) {
                flushP(); closeL(); let n = line[r].filter { $0 == "#" }.count
                out += "<h\(n)>" + mdInline(String(line[r.upperBound...]).trimmingCharacters(in: CharacterSet(charactersIn: "# "))) + "</h\(n)>"
            } else if let r = line.range(of: #"^\s*[-*+]\s+"#, options: .regularExpression) {
                flushP(); if list != "ul" { closeL(); out += "<ul>"; list = "ul" }; out += "<li>" + mdInline(String(line[r.upperBound...])) + "</li>"
            } else if let r = line.range(of: #"^\s*\d+[.)]\s+"#, options: .regularExpression) {
                flushP(); if list != "ol" { closeL(); out += "<ol>"; list = "ol" }; out += "<li>" + mdInline(String(line[r.upperBound...])) + "</li>"
            } else if line.trimmingCharacters(in: .whitespaces).isEmpty { flushP(); closeL() }
            else if line.hasPrefix(">") { flushP(); closeL(); out += "<blockquote>" + mdInline(line.dropFirst().trimmingCharacters(in: .whitespaces)) + "</blockquote>" }
            else { closeL(); para += line + " " }
        }
        flushP(); closeL()
        return out
    }

    static func toMarkdown(_ html: String) -> String {
        var s = ""; var lists: [String] = []; var n = 0; var href: String?
        for t in tokens(html) {
            switch t {
            case .text(let x): s += x.replacingOccurrences(of: "\u{a0}", with: " ")
            case .open(let tag, let a, _):
                switch tag {
                case "h1", "h2", "h3", "h4", "h5", "h6": s += String(repeating: "#", count: Int(String(tag.last!)) ?? 1) + " "
                case "b", "strong": s += "**"; case "i", "em": s += "*"; case "s", "strike", "del": s += "~~"; case "code": s += "`"
                case "br": s += "  \n"
                case "ul", "ol": lists.append(tag); n = 0
                case "li": n += 1; s += lists.last == "ol" ? "\(n). " : "- "
                case "a": href = a["href"]; s += "["
                case "blockquote": s += "> "
                default: break
                }
            case .close(let tag):
                switch tag {
                case "h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "blockquote": s += "\n\n"
                case "li": s += "\n"
                case "ul", "ol": _ = lists.popLast(); s += "\n"
                case "b", "strong": s += "**"; case "i", "em": s += "*"; case "s", "strike", "del": s += "~~"; case "code": s += "`"
                case "a": s += "](\(href ?? ""))"; href = nil
                default: break
                }
            }
        }
        return s.replacingOccurrences(of: #"\n{3,}"#, with: "\n\n", options: .regularExpression).trimmingCharacters(in: .whitespacesAndNewlines) + "\n"
    }

    static func fromOdt(_ data: Data) throws -> String {
        let f = try Zip.read(data)
        guard let c = f["content.xml"], let root = XNode.parse(c) else { throw NSError(domain: "Write", code: 2, userInfo: [NSLocalizedDescriptionKey: "This is not an OpenDocument text (.odt)."]) }
        var bold = Set<String>(), italic = Set<String>()
        for st in root.deep("style") {
            guard let tp = st.kid("text-properties") else { continue }
            let n = st.attrs["style:name"] ?? st.attrs["name"] ?? ""
            if tp.attrs["fo:font-weight"] == "bold" { bold.insert(n) }
            if tp.attrs["fo:font-style"] == "italic" { italic.insert(n) }
        }
        func inline(_ n: XNode) -> String {
            n.kids.map { k -> String in
                switch k.name {
                case "#text": return esc(k.text)
                case "span":
                    let s = k.attrs["text:style-name"] ?? ""
                    var t = inline(k); if italic.contains(s) { t = "<i>\(t)</i>" }; if bold.contains(s) { t = "<b>\(t)</b>" }; return t
                case "a": return "<a href=\"\(esc(k.attrs["xlink:href"] ?? ""))\">" + inline(k) + "</a>"
                case "s": return String(repeating: " ", count: Int(k.attrs["text:c"] ?? "1") ?? 1)
                case "tab": return "&emsp;"
                case "line-break": return "<br>"
                default: return inline(k)
                }
            }.joined()
        }
        func block(_ n: XNode) -> String {
            n.kids.map { k -> String in
                switch k.name {
                case "h": let l = min(6, max(1, Int(k.attrs["text:outline-level"] ?? "1") ?? 1)); return "<h\(l)>" + inline(k) + "</h\(l)>"
                case "p": return "<p>" + inline(k) + "</p>"
                case "list": return "<ul>" + k.all("list-item").map { "<li>" + $0.kids.map(inline).joined() + "</li>" }.joined() + "</ul>"
                case "table": return "<table>" + k.deep("table-row").map { "<tr>" + $0.all("table-cell").map { "<td>" + inline($0) + "</td>" }.joined() + "</tr>" }.joined() + "</table>"
                case "section", "text": return block(k)
                default: return ""
                }
            }.joined()
        }
        guard let body = root.deep("text").first else { return "" }
        return block(body)
    }

    static func fromDdoc(_ data: Data) throws -> String {
        let f = try Zip.read(data)
        guard String(data: f["manifest.json"] ?? Data(), encoding: .utf8)?.contains("digonto-write") == true, let d = f["document.docx"] else {
            throw NSError(domain: "Write", code: 3, userInfo: [NSLocalizedDescriptionKey: "This is not a Digonto Write document."])
        }
        return try Docx.toHtml(d)
    }

    static func toDdoc(_ html: String) throws -> Data {
        try Zip.write([("manifest.json", Data("{\"app\": \"digonto-write\", \"format\": 1, \"content\": \"document.docx\"}".utf8)), ("document.docx", try Docx.fromHtml(html))])
    }
}

enum DocFile {
    static let writable: Set<String> = ["docx", "ddoc", "md", "txt", "html"]

    static func read(_ data: Data, ext: String) throws -> String {
        switch ext.lowercased() {
        case "docx", "docm", "dotx": return try Docx.toHtml(data)
        case "ddoc": return try Html.fromDdoc(data)
        case "odt", "ott": return try Html.fromOdt(data)
        case "md", "markdown": return Html.fromMarkdown(String(decoding: data, as: UTF8.self))
        case "html", "htm":
            let s = String(decoding: data, as: UTF8.self)
            if let r = s.range(of: #"(?is)<body[^>]*>(.*)</body>"#, options: .regularExpression) {
                let inner = s[r]; let start = inner.firstIndex(of: ">").map { inner.index(after: $0) } ?? inner.startIndex
                return String(inner[start...].dropLast(7))
            }
            return s
        case "doc": throw NSError(domain: "Write", code: 4, userInfo: [NSLocalizedDescriptionKey: "Old Word .doc files are not supported - save it as DOCX on the computer."])
        default: return Html.fromText(String(decoding: data, as: UTF8.self))
        }
    }

    static func bytes(_ html: String, ext: String, title: String) throws -> Data {
        switch ext.lowercased() {
        case "ddoc": return try Html.toDdoc(html)
        case "md": return Data(Html.toMarkdown(html).utf8)
        case "txt": return Data(Html.toText(html).utf8)
        case "html": return Data("<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\"><title>\(esc(title))</title></head><body>\n\(html)\n</body></html>\n".utf8)
        default: return try Docx.fromHtml(html)
        }
    }
}
