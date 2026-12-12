// Optional macOS release check. The Python fixture supplies viewer.html.
import Cocoa
import WebKit

private final class BrowserProbe: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
    private var window: NSWindow!
    private var browser: WKWebView!

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.body as? String == "complete" else {
            print("Browser assertion failed:", message.body)
            exit(1)
        }
        print("WebKit viewport checks passed")
        NSApp.terminate(nil)
    }

    func start() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.add(self, name: "report")
        let diagnostics = """
        const report = message => window.webkit.messageHandlers.report.postMessage(message);
        window.addEventListener("error", e => report(e.message));
        window.addEventListener("securitypolicyviolation", e => report(e.violatedDirective));
        """
        config.userContentController.addUserScript(
            WKUserScript(source: diagnostics, injectionTime: .atDocumentStart, forMainFrameOnly: true)
        )
        let frame = NSRect(x: -1800, y: 0, width: 1380, height: 860)
        window = NSWindow(contentRect: frame, styleMask: .borderless, backing: .buffered, defer: false)
        browser = WKWebView(frame: NSRect(origin: .zero, size: frame.size), configuration: config)
        window.contentView = browser
        window.orderBack(nil)
        browser.navigationDelegate = self
        let html = URL(fileURLWithPath: FileManager.default.currentDirectoryPath).appendingPathComponent("viewer.html")
        browser.loadFileURL(html, allowingReadAccessTo: html)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        let probe = """
        (() => {
          const get = id => document.getElementById(id);
          const read = () => get('readout').textContent;
          const verify = (valid, context) => {
            if (!valid) throw new Error(context + ' / ' + read());
          };
          const canvas = document.querySelector('#viewport canvas');
          verify(canvas && get('failure').hidden, 'WebGL 2 unavailable');
          const {x, y, width, height} = canvas.getBoundingClientRect();
          const click = selector => document.querySelector(selector).click();
          // Synthetic events have no native device capture. Keep OrbitControls connected.
          canvas.setPointerCapture = canvas.releasePointerCapture = () => {};
          const pick = (dx = 0) => {
            for (const type of ['pointerdown', 'pointerup']) {
              canvas.dispatchEvent(new PointerEvent(type, {
                clientX:x + width/2 + dx, clientY:y + height/2, button:0, pointerId:2, isPrimary:true
              }));
            }
          };
          for (const view of ['front', 'side', 'iso', 'top']) click('[data-view=' + view + ']');
          const span = () => parseFloat(get('scale').textContent.split(' ')[2]);
          const original = span();
          canvas.dispatchEvent(new WheelEvent('wheel', {deltaY:-80, cancelable:true}));
          verify(span() < original, 'zoom');
          click('#fit');
          const px = width / span();
          for (const [mode, result] of [['part','pin'], ['body','volume'], ['face','area'], ['edge','length']]) {
            click('[data-pick=' + mode + ']');
            pick(mode === 'edge' ? 12 * px : 0);
            verify(read().includes(result), mode);
          }
          click('#measure');
          pick(); pick(5 * px);
          verify(read().includes('Mesh distance'), 'measurement');
          click('#measure');
          click('.part input');
          verify(get('status').textContent.startsWith('1 / 2'), 'hide');
          const rows = get('checks').querySelectorAll('.check');
          const values = row => Array.from(row.querySelectorAll('dd'), node => node.textContent);
          verify(!get('checkList').hidden && get('checkCount').textContent === '2 / 4 passed', 'check count');
          verify(rows[0].querySelector('.pass') && values(rows[0]).join(',') === '24,±1e-8,24,0', 'CAD diameter');
          verify(rows[1].querySelector('.fail') && rows[1].textContent.includes('mm³'), 'volume failure');
          verify(rows[3].textContent.includes('No result') && values(rows[3])[2] === '—', 'absent measurement');
          verify(!get('unsafe') && values(rows[3])[0].includes('<img'), 'inert target text');
          click('#checks summary');
          verify(rows[0].querySelector('details').open && rows[0].textContent.includes('CYLINDER'), 'selector');
          click('[data-axis=Z]');
          click('#compare');
          rows[1].querySelector('button').click();
          verify(get('status').textContent.startsWith('1 / 2') && read().includes('unit.base') &&
            read().includes('Fail') && rows[1].classList.contains('related'), 'check isolation');
          verify(get('clip').hidden && get('compare').getAttribute('aria-pressed') === 'false', 'current revision');
          rows[2].querySelector('button').click();
          verify(get('status').textContent.startsWith('2 / 2') && read().includes('Whole model'), 'whole model');
          click('.part button');
          verify(rows[1].classList.contains('related') && !rows[0].classList.contains('related'), 'reverse link');
          click('#show');
          verify(!document.querySelector('.check.related'), 'clear check highlight');
          click('#xray'); click('#xray');
          click('#compare');
          verify(read().includes('previous'), 'previous revision');
          click('#compare');
          click('[data-axis=Y]');
          verify(read().includes('Cut at Y'), 'clip');
          get('explode').value = '70';
          get('explode').dispatchEvent(new Event('input'));
          click('#clashes button');
          verify(read().includes('centroid'), 'conflict isolation');
          const encode = canvas.toBlob;
          canvas.toBlob = function(callback, mime) {
            verify(Math.max(this.width, this.height) === 3840, 'high-resolution output');
            encode.call(this, blob => report(blob && blob.type === 'image/png' && blob.size > 4000
              ? 'complete' : 'PNG encoding error'), mime);
          };
          click('#save');
        })()
        """
        webView.evaluateJavaScript(probe) { _, error in
            if let error = error {
                print("Browser execution failed:", error)
                exit(1)
            }
        }
    }
}

private let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
private let probe = BrowserProbe()
probe.start()
DispatchQueue.main.asyncAfter(deadline: .now() + 35) {
    print("Timed out waiting for browser checks")
    exit(1)
}
app.run()
