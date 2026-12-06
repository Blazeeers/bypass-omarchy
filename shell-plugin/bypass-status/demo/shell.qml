pragma ComponentBehavior: Bound

// Демо-конфиг Quickshell для Ф1b-1: показывает каркас панели без живой
// оболочки. Как spike/, внутри demo/ лежат симлинки components и pages:
// Quickshell не резолвит импорт вне корня конфига.
//
// Запуск (из корня репозитория):
//   QML_IMPORT_PATH=/tmp/opencode/qmlmods \
//   OMAVPN_CTL=/bin/false \
//     timeout 15s qs -p "$PWD/shell-plugin/bypass-status/demo"
//
// QML_IMPORT_PATH нужен для qs.Commons (Style/Color из /usr/share/omarchy/shell);
// OMAVPN_CTL=/bin/false не даёт Backend поднять настоящий omavpnctl, пока
// агента нет. Через ~5 с печатает значения и выходит.
import QtQuick
import Quickshell
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import "components"
import "pages"

ShellRoot {
  id: root

  readonly property var tabs: [
    { id: "dashboard", label: "Главная" },
    { id: "settings", label: "Настройки" }
  ]
  property int currentIndex: 0
  property int ticks: 0

  // Пока агента нет, показываем правдоподобный снимок: демо должно проверять
  // вёрстку, а не ждать systemd-юнит.
  readonly property var sample: ({
    rev: 1841,
    updated: 1765000000,
    icon: { level: "ok", busy: false },
    vpn: { installed: true, state: "on", mode: "tun" },
    health: { checked: 1764999820, stale: false, level: "ok" },
    updates: { checked: 1764990000, outdated: [] },
    activity: []
  })
  readonly property bool agentLive: Backend.snapshot !== null && Backend.snapshot !== undefined
    && Number(Backend.snapshot.rev || 0) > 0
  readonly property var shown: root.agentLive ? Backend.snapshot : root.sample

  readonly property var pages: [root.dashboardPage, root.settingsPage]
  readonly property Component dashboardPage: Component {
    DashboardPage { snapshot: root.shown }
  }
  readonly property Component settingsPage: Component {
    SettingsPage { snapshot: root.shown }
  }

  PanelWindow {
    id: win
    visible: true
    anchors {
      top: true
      bottom: true
      left: true
      right: true
    }
    color: "transparent"
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.namespace: "omavpn-v4-demo"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None

    // Карточка как в KeyboardPanel: тот же радиус, фон и рамка темы.
    Rectangle {
      id: card
      width: Math.min(Style.space(440), parent.width - Style.space(48))
      height: Math.min(Style.space(640), parent.height - Style.space(48))
      anchors.centerIn: parent
      radius: Style.cornerRadius > 0 ? Style.space(12) : 0
      color: Commons.Color.background
      border.width: Math.max(1, Style.space(1))
      border.color: Commons.Color.accent

      Column {
        anchors.fill: parent
        anchors.margins: Style.spacing.popupPadding
        spacing: Style.space(10)

        Header {
          id: header
          width: parent.width
          snapshot: root.shown
          foreground: Commons.Color.foreground
          accent: Commons.Color.accent
          urgent: Commons.Color.urgent
          onSettingsRequested: root.currentIndex = 1
        }

        TabStrip {
          id: strip
          width: parent.width
          model: root.tabs
          currentIndex: root.currentIndex
          foreground: Commons.Color.foreground
          accent: Commons.Color.accent
          onActivated: function(index) { root.currentIndex = index }
        }

        Flickable {
          width: parent.width
          height: Math.max(0, parent.height - header.implicitHeight
                           - strip.implicitHeight - parent.spacing * 2)
          contentWidth: width
          contentHeight: view.implicitHeight
          clip: true
          boundsBehavior: Flickable.StopAtBounds
          interactive: contentHeight > height

          TabView {
            id: view
            width: parent.width
            model: root.pages
            currentIndex: root.currentIndex
          }
        }
      }
    }
  }

  Component.onCompleted: {
    console.log("DEMO start", JSON.stringify({
      socket: Backend.socketPath,
      ctl: Backend.ctlPath,
      tabs: root.tabs.length
    }))
  }

  Connections {
    target: Backend

    function onSnapshotChanged() {
      var snap = Backend.snapshot || {}
      if (Number(snap.rev || 0) <= 0) return
      console.log("DEMO agent state rev=" + snap.rev
        + " level=" + (snap.icon ? snap.icon.level : "?"))
    }

    function onLastErrorChanged() {
      if (Backend.lastError !== "") console.log("DEMO backend note:", Backend.lastError)
    }
  }

  Timer {
    interval: 1000
    repeat: true
    running: true
    onTriggered: {
      root.ticks += 1
      if (root.ticks === 2) {
        console.log("DEMO values", JSON.stringify({
          source: root.agentLive ? "agent" : "sample",
          rev: root.shown.rev,
          level: root.shown.icon.level,
          tabs: strip.model.length,
          connected: Backend.connected
        }))
      }
      if (root.ticks >= 5) {
        console.log("DEMO done")
        Qt.exit(0)
      }
    }
  }
}
