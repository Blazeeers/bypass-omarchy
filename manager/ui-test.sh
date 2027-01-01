#!/bin/bash
set -euo pipefail
work=$(mktemp -d)
cp -r plugin "$work/"
cd "$work"
export QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software HOME=$work XDG_RUNTIME_DIR=$work/run
mkdir -p run .local/share/bypass-omarchy/bin Commons Ui
chmod 700 run
cat >.local/share/bypass-omarchy/bin/omarchy-manager <<'MOCK'
#!/bin/bash
if [[ "$1" == import ]]; then
  read -r secret || :
  [[ "$secret" == "check-stdin" ]] || exit 4
  echo '{"count":1}'
elif [[ "$1" == modules ]]; then
  echo '{"items":[{"module_id":"tg-ws-proxy","profiles":["demo"],"autostart":"off","enabled":true,"observed":"stopped"}]}'
else
  echo '{"level":"off","state":"stopped","graph":{"generation":1,"nodes":[{"id":"session","state":"stopped"}],"edges":[{"from":"session","to":"executor"}]},"subscription":{"saved":true,"updated":42,"hours":24}}'
fi
MOCK
chmod +x .local/share/bypass-omarchy/bin/omarchy-manager
cat >Commons/Style.qml <<'Q'
pragma Singleton
import QtQuick
QtObject { function space(n) { return n } }
Q
cat >Commons/Color.qml <<'Q'
pragma Singleton
import QtQuick
QtObject {
    readonly property color foreground: "#eeeeee"
    readonly property color urgent: "#ee5555"
    readonly property color accent: "#77ccff"
    readonly property color warning: "#ddaa44"
    readonly property color muted: "#777777"
    readonly property color background: "#141619"
}
Q
cat >Ui/Panel.qml <<'Q'
import QtQuick
Item {
    property string moduleName
    property string ipcTarget
    property bool manageIpc
    property var bar: null
    property bool opened: false
    function setting(key, value) { return value }
    function toggle() { opened = !opened }
    function close() { opened = false }
}
Q
cat >Ui/BarIconButton.qml <<'Q'
import QtQuick
Item {
    property var bar
    property bool active
    property color activeColor
    property string tooltipText
    property Component iconComponent
    signal pressed()
    Loader { sourceComponent: parent.iconComponent }
}
Q
cat >Ui/KeyboardPanel.qml <<'Q'
import QtQuick
Item {
    property var anchorItem
    property var owner
    property var bar
    property bool open
    signal closed()
    property real contentWidth
    property real contentHeight
    property var focusTarget
    width: contentWidth
    height: contentHeight
    function fittedContentWidth(n) { return n }
    function fittedContentHeight(n,m) { return Math.min(n,m) }
}
Q
echo 'import QtQuick
Item { signal closeRequested() }' >Ui/PanelKeyCatcher.qml
sed -i '/^  id: root$/a\  property alias testBoard: mainBoard\n  property alias testWindow: dashboard' plugin/PanelV4.qml
cat >shell.qml <<'Q'
import Quickshell
import QtQuick
import "plugin"
ShellRoot {
    PanelV4 { id: view }
    Timer {
        interval: 220
        running: true
        repeat: true
        property int step: 0
        onTriggered: {
            if (view.refreshing || view.snap.state !== "stopped") return
            if (step === 0) { view.toggle(); view.testWindow.show() }
            if (step < 8) view.testBoard.tab = step
            if (step === 8) view.execute("import",["links"],"check-stdin")
            if (step === 9) {
                if (view.extra.count === 1) console.log("PANEL_SMOKE_OK")
                Qt.quit()
            }
            step++
        }
    }
}
Q
timeout 25s dbus-run-session -- qs -p "$work/shell.qml" 2>&1 | tee trace || { cat trace; exit 1; }
grep -q PANEL_SMOKE_OK trace
if grep -E 'ReferenceError|TypeError|is not a type|Unable to assign|Binding loop|Cannot assign' trace; then exit 1; fi
