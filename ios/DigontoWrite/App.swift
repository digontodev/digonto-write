import SwiftUI
import UIKit
import WebKit
import UniformTypeIdentifiers

// Digonto Write for iPhone and iPad: open, edit and save Word (.docx), ODT, Markdown, text and .ddoc documents,
// with a formatting bar. PDF via Share › Print › Save to Files. No internet.

enum Dg {
    /// cards and bars: white in light mode, dark plum in dark mode
    static let card = dyn(0xFFFFFF, 0x221A36)
    static let wineFixed = Color(red: 0x8A / 255, green: 0x21 / 255, blue: 0x50 / 255)
    /// a colour that follows the device: light-mode value, dark-mode value
    static func dyn(_ light: UInt32, _ dark: UInt32) -> Color {
        func c(_ v: UInt32) -> UIColor { UIColor(red: CGFloat((v >> 16) & 255) / 255, green: CGFloat((v >> 8) & 255) / 255, blue: CGFloat(v & 255) / 255, alpha: 1) }
        return Color(UIColor { $0.userInterfaceStyle == .dark ? c(dark) : c(light) })
    }
    static let night = Color(red: 0x1D / 255, green: 0x15 / 255, blue: 0x48 / 255)
    static let plum = Color(red: 0x4A / 255, green: 0x1F / 255, blue: 0x6E / 255)
    static let wine = dyn(0x8A2150, 0xFF8FA8)      // text/icons: wine in light, soft rose in dark
    static let ink = dyn(0x1B1040, 0xF3EEFA)
    static let soft = dyn(0x8A7FA6, 0xA99FC4)
    static let paper = dyn(0xF6F2FA, 0x2B2240)
    static let rose = Color(red: 1, green: 0x6F / 255, blue: 0x8E / 255)
    static let amber = Color(red: 1, green: 0xB0 / 255, blue: 0x5A / 255)
    static let deep = dyn(0x2A1241, 0xFFFFFF)
    static let dusk = LinearGradient(colors: [night, plum, wineFixed], startPoint: .topLeading, endPoint: .bottomTrailing)
    static let main = LinearGradient(colors: [rose, amber], startPoint: .leading, endPoint: .trailing)
}

struct Opened: Identifiable { let id = UUID(); let url: URL? }

@main
struct DigontoWriteApp: App {
    @State private var opened: Opened?
    var body: some Scene {
        WindowGroup {
            OpeningHost(title: "Digonto Write") {
                HomeView(opened: $opened).tint(Dg.wine)
                    .onOpenURL { opened = Opened(url: $0) }
        
            }
        }
    }
}

enum Recent {
    static func list() -> [URL] {
        (UserDefaults.standard.array(forKey: "recent") as? [Data] ?? []).compactMap { d in
            var stale = false
            return try? URL(resolvingBookmarkData: d, bookmarkDataIsStale: &stale)
        }
    }
    static func add(_ u: URL) {
        guard let b = try? u.bookmarkData() else { return }
        var l = (UserDefaults.standard.array(forKey: "recent") as? [Data] ?? []).filter { d in
            var s = false; return (try? URL(resolvingBookmarkData: d, bookmarkDataIsStale: &s)) != u
        }
        l.insert(b, at: 0)
        UserDefaults.standard.set(Array(l.prefix(20)), forKey: "recent")
    }
}

struct HomeView: View {
    @Binding var opened: Opened?
    @State private var importing = false
    @State private var recent: [URL] = []

    var body: some View {
        VStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Digonto Write").font(.title2.bold()).foregroundStyle(.white)
                Text("Documents - DOCX, ODT, Markdown, PDF").font(.caption).foregroundStyle(.white.opacity(0.8))
            }
            .frame(maxWidth: .infinity, alignment: .leading).padding(.horizontal, 18).padding(.vertical, 14)
            .background(Dg.dusk.ignoresSafeArea(edges: .top))
            List {
                Section {
                    Button { opened = Opened(url: nil) } label: {
                        Text("New document").font(.headline).foregroundStyle(.white).frame(maxWidth: .infinity).padding(.vertical, 12)
                            .background(RoundedRectangle(cornerRadius: 14).fill(Dg.main))
                    }.listRowBackground(Color.clear)
                    Button("Open…") { importing = true }.frame(maxWidth: .infinity)
                }
                if !recent.isEmpty {
                    Section("Recent") {
                        ForEach(recent, id: \.self) { u in
                            Button(u.lastPathComponent) { opened = Opened(url: u) }.foregroundStyle(Dg.ink)
                        }
                    }
                }
            }
        }
        .background(Dg.paper)
        .onAppear { recent = Recent.list() }
        .fileImporter(isPresented: $importing, allowedContentTypes: [UTType("org.openxmlformats.wordprocessingml.document") ?? .data, UTType("org.oasis-open.opendocument.text") ?? .data, .plainText, .html, UTType(filenameExtension: "md") ?? .text, .data]) { r in
            if case .success(let u) = r { opened = Opened(url: u) }
        }
        .fullScreenCover(item: $opened, onDismiss: { recent = Recent.list() }) { o in EditorView(url: o.url) }
    }
}

/// the page: the same editor.html as on Android, in a WKWebView
final class Page: NSObject, ObservableObject, WKScriptMessageHandler, WKNavigationDelegate {
    let web: WKWebView
    @Published var dirty = false
    @Published var state = ""
    private var ready = false
    private var pending: String?

    override init() {
        let cfg = WKWebViewConfiguration()
        let ucc = WKUserContentController()
        ucc.addUserScript(WKUserScript(source: "window.Dg = { changed: function(){ webkit.messageHandlers.dg.postMessage('c'); }, state: function(s){ webkit.messageHandlers.dg.postMessage('s' + s); } };",
                                       injectionTime: .atDocumentStart, forMainFrameOnly: true))
        cfg.userContentController = ucc
        web = WKWebView(frame: .zero, configuration: cfg)
        super.init()
        ucc.add(self, name: "dg")
        web.navigationDelegate = self
        if let u = Bundle.main.url(forResource: "editor", withExtension: "html") { web.loadFileURL(u, allowingReadAccessTo: u.deletingLastPathComponent()) }
    }

    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
        guard let s = m.body as? String else { return }
        if s == "c" { dirty = true } else if s.hasPrefix("s") { state = String(s.dropFirst()) }
    }

    func webView(_ w: WKWebView, didFinish n: WKNavigation!) { ready = true; if let p = pending { set(p) } }
    func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(a.navigationType == .other ? .allow : .cancel)
    }

    func set(_ html: String) {
        guard ready else { pending = html; return }
        pending = nil
        let lit = String(data: try! JSONSerialization.data(withJSONObject: [html]), encoding: .utf8)!
        web.evaluateJavaScript("setHtml(\(lit)[0])")
        dirty = false
    }

    func js(_ s: String) { web.evaluateJavaScript(s) }

    func html() async -> String { (try? await web.evaluateJavaScript("getHtml()") as? String) ?? "" }
}

struct WebWrap: UIViewRepresentable {
    let page: Page
    func makeUIView(context: Context) -> WKWebView { page.web }
    func updateUIView(_ v: WKWebView, context: Context) {}
}

struct EditorView: View {
    let url: URL?
    @Environment(\.dismiss) private var dismiss
    @StateObject private var page = Page()
    @State private var name = "New document"
    @State private var target: URL?
    @State private var message: String?
    @State private var exporting: ExportDoc?
    @State private var askLink = false
    @State private var link = "https://"
    @State private var confirmClose = false
    @State private var pickImage = false
    @State private var shareURL: URL?

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                WebWrap(page: page)
                toolbar
            }
            .navigationTitle((page.dirty ? "• " : "") + name)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Close") { if page.dirty { confirmClose = true } else { dismiss() } } }
                ToolbarItemGroup(placement: .primaryAction) {
                    Button("Save") { Task { await save(to: target) } }
                    Menu {
                        Button("Save as Word (.docx)") { Task { await saveAs("docx") } }
                        Button("Save as Markdown (.md)") { Task { await saveAs("md") } }
                        Button("Save as text (.txt)") { Task { await saveAs("txt") } }
                        Button("Save as Digonto Write (.ddoc)") { Task { await saveAs("ddoc") } }
                        Button("Make a PDF…") { Task { await pdf() } }
                        Button("Word count") { page.web.evaluateJavaScript("words()") { v, _ in message = "\(v ?? 0) words" } }
                    } label: { Image(systemName: "ellipsis.circle") }
                }
            }
            .task { await load() }
            .alert(message ?? "", isPresented: Binding(get: { message != nil }, set: { if !$0 { message = nil } })) { Button("OK") {} }
            .alert("Link (select the text first)", isPresented: $askLink) {
                TextField("https://", text: $link).textInputAutocapitalization(.never)
                Button("Add") { page.js("link(\(jsString(link)))") }
                Button("Cancel", role: .cancel) {}
            }
            .confirmationDialog("Save changes?", isPresented: $confirmClose, titleVisibility: .visible) {
                Button("Save") { Task { if await save(to: target) { dismiss() } } }
                Button("Don't save", role: .destructive) { dismiss() }
            }
            .fileExporter(isPresented: Binding(get: { exporting != nil }, set: { if !$0 { exporting = nil } }), document: exporting, contentType: .data,
                          defaultFilename: exporting?.filename) { r in
                if case .success(let u) = r { target = u; name = u.lastPathComponent; page.dirty = false; Recent.add(u) }
                exporting = nil
            }
            .sheet(isPresented: $pickImage) { ImagePicker { data in
                if let d = data { page.js("image(\(jsString("data:image/jpeg;base64," + d.base64EncodedString())))") }
            } }
            .sheet(item: Binding(get: { shareURL.map { SharedFile(url: $0) } }, set: { shareURL = $0?.url })) { s in ShareSheet(items: [s.url]) }
        }
    }

    private func jsString(_ s: String) -> String { String(data: try! JSONSerialization.data(withJSONObject: [s]), encoding: .utf8)! + "[0]" }

    private var toolbar: some View {
        let st = page.state
        let flags = Array(st.prefix(6))
        let block = st.split(separator: "|").dropFirst().first.map(String.init)?.lowercased() ?? ""
        func on(_ i: Int) -> Bool { i < flags.count && flags[i] == "1" }
        return ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 18) {
                tb("arrow.uturn.backward") { page.js("exec('undo')") }
                tb("arrow.uturn.forward") { page.js("exec('redo')") }
                tb("bold", on(0)) { page.js("exec('bold')") }
                tb("italic", on(1)) { page.js("exec('italic')") }
                tb("underline", on(2)) { page.js("exec('underline')") }
                tb("strikethrough", on(3)) { page.js("exec('strikeThrough')") }
                tt("H1", block == "h1") { page.js("block('h1')") }
                tt("H2", block == "h2") { page.js("block('h2')") }
                tt("H3", block == "h3") { page.js("block('h3')") }
                tt("¶", false) { page.js("block('p')") }
                tb("list.bullet", on(4)) { page.js("exec('insertUnorderedList')") }
                tb("list.number", on(5)) { page.js("exec('insertOrderedList')") }
                tb("text.alignleft") { page.js("exec('justifyLeft')") }
                tb("text.aligncenter") { page.js("exec('justifyCenter')") }
                tb("text.alignright") { page.js("exec('justifyRight')") }
                Menu {
                    ForEach([("Black", "#000000"), ("Red", "#C0392B"), ("Orange", "#E0662A"), ("Green", "#1E9E7A"), ("Blue", "#1F6FD1"), ("Purple", "#7B3FE4")], id: \.0) { c in
                        Button(c.0) { page.js("exec('foreColor','\(c.1)')") }
                    }
                } label: { Image(systemName: "paintpalette").foregroundStyle(Dg.rose) }
                tb("photo") { pickImage = true }
                tb("link") { askLink = true }
                Menu {
                    ForEach([(2, 2), (3, 3), (4, 3), (5, 4)], id: \.0) { rc in Button("\(rc.0) × \(rc.1)") { page.js("table(\(rc.0),\(rc.1))") } }
                } label: { Image(systemName: "tablecells").foregroundStyle(.white) }
            }
            .padding(.horizontal, 16).padding(.vertical, 12)
        }
        .background(Dg.dusk)
    }

    private func tb(_ icon: String, _ active: Bool = false, _ go: @escaping () -> Void) -> some View {
        Button(action: go) { Image(systemName: icon).foregroundStyle(active ? Dg.rose : .white) }
    }
    private func tt(_ t: String, _ active: Bool, _ go: @escaping () -> Void) -> some View {
        Button(action: go) { Text(t).bold().foregroundStyle(active ? Dg.rose : .white) }
    }

    private func load() async {
        guard let u = url else { return }
        let ok = u.startAccessingSecurityScopedResource(); defer { if ok { u.stopAccessingSecurityScopedResource() } }
        do {
            let d = try Data(contentsOf: u)
            page.set(try DocFile.read(d, ext: u.pathExtension))
            name = u.lastPathComponent
            target = DocFile.writable.contains(u.pathExtension.lowercased()) ? u : nil
            Recent.add(u)
        } catch { message = "Cannot open: \(error.localizedDescription)" }
    }

    @discardableResult private func save(to u: URL?) async -> Bool {
        guard let u else { await saveAs("docx"); return false }
        let h = await page.html()
        let ok = u.startAccessingSecurityScopedResource(); defer { if ok { u.stopAccessingSecurityScopedResource() } }
        do {
            try DocFile.bytes(h, ext: u.pathExtension, title: u.deletingPathExtension().lastPathComponent).write(to: u, options: .atomic)
            page.dirty = false; return true
        } catch { message = "Could not save here (\(error.localizedDescription)). Use Save as."; return false }
    }

    private func saveAs(_ ext: String) async {
        let h = await page.html()
        let base = (target?.deletingPathExtension().lastPathComponent ?? url?.deletingPathExtension().lastPathComponent) ?? "Document"
        do { exporting = ExportDoc(data: try DocFile.bytes(h, ext: ext, title: base), filename: base + "." + ext) }
        catch { message = error.localizedDescription }
    }

    private func pdf() async {
        do {
            let d = try await page.web.pdf(configuration: WKPDFConfiguration())
            let u = FileManager.default.temporaryDirectory.appendingPathComponent(((target ?? url)?.deletingPathExtension().lastPathComponent ?? "Document") + ".pdf")
            try d.write(to: u)
            shareURL = u
        } catch { message = "Could not make the PDF: \(error.localizedDescription)" }
    }
}

struct ExportDoc: FileDocument {
    static var readableContentTypes: [UTType] { [.data] }
    let data: Data
    let filename: String
    init(data: Data, filename: String) { self.data = data; self.filename = filename }
    init(configuration: ReadConfiguration) throws { data = configuration.file.regularFileContents ?? Data(); filename = "Document" }
    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper { FileWrapper(regularFileWithContents: data) }
}

struct SharedFile: Identifiable { let url: URL; var id: String { url.path } }

struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]
    func makeUIViewController(context: Context) -> UIActivityViewController { UIActivityViewController(activityItems: items, applicationActivities: nil) }
    func updateUIViewController(_ vc: UIActivityViewController, context: Context) {}
}

/// a photo for the document, made smaller (phone photos are huge)
struct ImagePicker: UIViewControllerRepresentable {
    let done: (Data?) -> Void
    func makeCoordinator() -> C { C(done) }
    func makeUIViewController(context: Context) -> UIImagePickerController {
        let p = UIImagePickerController(); p.sourceType = .photoLibrary; p.delegate = context.coordinator; return p
    }
    func updateUIViewController(_ vc: UIImagePickerController, context: Context) {}
    final class C: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        let done: (Data?) -> Void
        init(_ d: @escaping (Data?) -> Void) { done = d }
        func imagePickerController(_ p: UIImagePickerController, didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]) {
            var out: Data?
            if let img = info[.originalImage] as? UIImage {
                let long = max(img.size.width, img.size.height), s = min(1, 1600 / long)
                let size = CGSize(width: img.size.width * s, height: img.size.height * s)
                out = UIGraphicsImageRenderer(size: size).image { _ in img.draw(in: CGRect(origin: .zero, size: size)) }.jpegData(compressionQuality: 0.85)
            }
            p.dismiss(animated: true); done(out)
        }
        func imagePickerControllerDidCancel(_ p: UIImagePickerController) { p.dismiss(animated: true); done(nil) }
    }
}
