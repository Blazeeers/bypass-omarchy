pragma ComponentBehavior: Bound

import Quickshell as QS
import Quickshell.Io
import QtQuick
import QtQuick.Window
import qs.Commons
import qs.Ui
import "components"

Panel {
  id: root

  moduleName: "io.github.blazeeers.manager"
  ipcTarget: root.moduleName
  manageIpc: false

  readonly property string clientPath: QS.Quickshell.env("HOME") + "/.local/share/bypass-omarchy/bin/omarchy-manager"
  property var extra: ({})
  property string category: ""
  property string inputBuffer: ""
  property string notice: ""
  function execute(name, args, input) {
    if (refreshing) return
    category = (name.startsWith("runtime-") || name.startsWith("module-") || name === "enable" || name === "disable") ? "modules" : name === "configure" ? "rules" : name === "refresh" ? "import" : name
    extra = ({})
    notice = ""
    inputBuffer = input || ""
    helper.stdinEnabled = name === "import"
    helper.command = [clientPath, name].concat(args || [])
    helper.running = true
  }
  Process {
    id: helper
    onStarted: {
      if (stdinEnabled) {
        write(root.inputBuffer)
        root.inputBuffer = ""
        stdinEnabled = false
      }
    }
    stdout: StdioCollector {
      onStreamFinished: {
        try {
          root.extra = JSON.parse(text)
          if (!root.extra.error && (root.extra.subscription || root.category === "schedule" || root.category === "forget"))
            root.snap = Object.assign({}, root.snap, {subscription:root.extra.subscription || root.extra})
          root.notice = root.extra.error || (root.category === "import" ?
              "Импортировано узлов: " + root.extra.count + ". Выберите сервер." : "")
        } catch (e) { root.notice = "Не получен ответ клиента" }
      }
    }
    onExited: function(code, status) {
      root.inputBuffer = ""
      if (code !== 0) root.notice = "Сбой клиента"
    }
  }
  property var snap: ({})
  readonly property bool stale: !snap.level || snap.level === "unknown"
  readonly property string level: snap.level || "unknown"
  readonly property bool busy: process.running && action !== "status" && action !== "details"
  readonly property bool refreshing: process.running || helper.running
  property string action: "status"
  function request(name, args) {
    if (refreshing) return
    if (name !== "status" && name !== "details") notice = ""
    if (name === "status" && dashboard.visible) name = "details"
    action = name
    process.command = [clientPath, name].concat(args || [])
    process.running = true
  }
  Process {
    id: process
    stdout: StdioCollector {
      onStreamFinished: {
        try { root.snap = JSON.parse(text) }
        catch (e) { root.snap = ({error: "Нет ответа от клиента"}) }
      }
    }
    onExited: function(code, status) {
      if (code !== 0) root.snap = ({error: "Проверьте установку клиента"})
    }
  }
  Timer {
    running: true
    triggeredOnStart: true
    repeat: true
    interval: root.opened || dashboard.visible ? 5000 : 30000
    onTriggered: root.request("status")
  }
  onOpenedChanged: if (opened) request("status")
  // Тихая иконка из настроек виджета: приглушаем, когда всё в порядке.
  readonly property bool quietBar: root.setting("quietBar", true) === true
  // bar.foreground/urgent на старте бывают undefined (бар ещё не собрал тему), и
  // прямое присваивание такого значения в color даёт в консоли
  // «Unable to assign [undefined] to QColor». Проверяем и подставляем роль темы,
  // а если и она не готова — литерал из палитры Omarchy. Вид не меняется.
  function safeColor(value, fallback) {
    return (value === undefined || value === null) ? fallback : value
  }
  readonly property color tintForeground: root.safeColor(
    root.bar ? root.bar.foreground : undefined,
    root.safeColor(Color.foreground, "#cacccc"))
  readonly property color tintUrgent: root.safeColor(
    root.bar ? root.bar.urgent : undefined,
    root.safeColor(Color.urgent, "#a55555"))
  readonly property color accentColor: root.safeColor(Color.accent, "#cacccc")
  readonly property color warningColor: root.safeColor(Color.warning, "#c4a35a")
  readonly property color mutedColor: root.safeColor(Color.muted, "#707880")
  readonly property color cutoutColor: root.safeColor(Color.background, "#101315")

  function levelText() {
    if (root.level === "ok") return "всё в порядке"
    if (root.level === "degraded") return "есть проблемы"
    if (root.level === "down") return "сбой"
    if (root.level === "off") return "выключено"
    return "нет данных"
  }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    active: true
    activeColor: root.level === "down" ? root.tintUrgent
      : (root.level === "degraded" ? root.warningColor : root.accentColor)
    tooltipText: root.stale ? "Обходы: данные устарели" : "Обходы: " + root.levelText()
    iconComponent: Component {
      StatusIcon {
        level: root.level
        busy: root.busy
        // Приглушаем только «всё хорошо» и «выключено»: проблемы видны всегда.
        opacity: (root.quietBar && (root.level === "ok" || root.level === "off")) ? 0.5 : 1.0
        tuning: false
        vpnSelecting: false
        size: Style.space(15)
        foreground: root.tintForeground
        accent: root.accentColor
        urgent: root.tintUrgent
        warning: root.warningColor
        muted: root.mutedColor
        cutout: root.cutoutColor
      }
    }
    onPressed: function() {
      // Правый клик — та же панель: действий без снапшота пока не делаем.
      root.toggle()
    }
  }

  KeyboardPanel {
    id: popup
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    onClosed: root.close()
    contentWidth: popup.fittedContentWidth(Style.space(382))
    contentHeight: popup.fittedContentHeight(Style.space(270), Style.space(320))
    focusTarget: keys
    PanelKeyCatcher {
      id: keys
      anchors.fill: parent
      onCloseRequested: popup.closed()
    }
    Board {
      anchors.fill: parent
      host: root
      onExpand: {
        root.close()
        dashboard.show()
        root.request("details")
        dashboard.raise()
        dashboard.requestActivate()
      }
    }
  }
  Window {
    id: dashboard
    width: Style.space(620)
    height: Style.space(760)
    minimumWidth: Style.space(390)
    minimumHeight: Style.space(400)
    color: root.cutoutColor
    title: "Обходы · Bypass Manager"
    onClosing: function(event) { event.accepted = false; dashboard.hide(); mainBoard.clearInput() }
    Board {
      id: mainBoard
      anchors.fill: parent
      anchors.margins: Style.space(22)
      host: root
      expanded: true
    }
  }
}

