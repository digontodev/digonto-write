package dev.digonto.write

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class DocxTest {
    @Test fun roundTrip() {
        val html = "<h1>Title</h1><p>Hello <b>bold</b> and <i>italic</i> <u>under</u> <s>gone</s> " +
            "<span style=\"color: rgb(200, 0, 0)\">red</span> <a href=\"https://digonto.dev\">link</a></p>" +
            "<p style=\"text-align: center\">middle</p><ul><li>one</li><li>two</li></ul><ol><li>first</li></ol>" +
            "<table><tr><td>a</td><td>b</td></tr></table>"
        val back = Docx.toHtml(Docx.fromHtml(html))
        assertTrue(back, back.contains("<h1>Title</h1>"))
        assertTrue(back, back.contains("<b>bold</b>"))
        assertTrue(back, back.contains("<i>italic</i>"))
        assertTrue(back, back.contains("<u>under</u>"))
        assertTrue(back, back.contains("<s>gone</s>"))
        assertTrue(back, back.contains("color:#C80000"))
        assertTrue(back, back.contains("href=\"https://digonto.dev\""))
        assertTrue(back, back.contains("text-align:center"))
        assertTrue(back, back.contains("<ul><li>one</li><li>two</li></ul>"))
        assertTrue(back, back.contains("<ol><li>first</li></ol>"))
        assertTrue(back, back.contains("<td>a</td><td>b</td>"))
    }

    @Test fun pictureSurvives() {
        // 1x1 PNG
        val png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        val back = Docx.toHtml(Docx.fromHtml("<p><img src=\"data:image/png;base64,$png\"></p>"))
        assertTrue(back, back.contains("data:image/png;base64,$png"))
        assertEquals(1, Html.imgInfo(java.util.Base64.getDecoder().decode(png)).w)
    }

    @Test fun lineBreaks() {
        val back = Docx.toHtml(Docx.fromHtml("<p>one<br>two</p>"))
        assertTrue(back, back.contains("one<br>two"))
    }

    @Test fun markdown() {
        val h = Html.fromMarkdown("# Hi\n\nSome **bold** and *it*.\n\n- a\n- b\n")
        assertEquals("<h1>Hi</h1><p>Some <b>bold</b> and <i>it</i>.</p><ul><li>a</li><li>b</li></ul>", h)
        assertEquals("# Hi\n\nSome **bold** and *it*.\n\n- a\n- b\n", Html.toMarkdown(h))
    }

    @Test fun text() {
        assertEquals("Hi\nSome bold.\n• a\n• b\n", Html.toText("<h1>Hi</h1><p>Some <b>bold</b>.</p><ul><li>a</li><li>b</li></ul>"))
    }

    @Test fun ddoc() {
        val back = Html.fromDdoc(Html.toDdoc("<p>keep</p>"))
        assertTrue(back.contains("keep"))
    }

    @Test fun entities() {
        val back = Docx.toHtml(Docx.fromHtml("<p>a &amp; b &lt;c&gt; caf&eacute;&nbsp;x</p>"))
        assertTrue(back, back.contains("a &amp; b &lt;c&gt;"))
    }
}
