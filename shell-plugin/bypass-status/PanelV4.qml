pragma ComponentBehavior: Bound

// Новая панель v4 для бара Omarchy (Ф1b-1). Рабочая Panel.qml не тронута —
// этот вход ещё не прописан в manifest.json и нужен для разработки/демо.
//
// Виджет ничего не решает: рисует Backend.snapshot.icon и открывает AppPanel.
// Действия — только через Backend.invoke(...) из страниц, когда они появятся.
import QtQuick
import qs.Commons
import qs.Ui
import "components"

Panel {
  id: root

  // Отдельный id: v4 не должен пересекаться с IPC рабочей панели.
  moduleName: "io.github.blazeers.omavpn.v4"
  ipcTarget: root.moduleName
  manageIpc: false

  readonly property var snap: (Backend.snapshot && typeof Backend.snapshot === "object")
    ? Backend.snapshot : ({})
  readonly property var iconState: (root.snap.icon && typeof root.snap.icon === "object")
    ? root.snap.icon : ({})
  readonly property string level: String(root.iconState.level || "unknown")
  readonly property bool busy: root.iconState.busy === true
  readonly property color tintForeground: root.bar ? root.bar.foreground : Color.foreground
  readonly property color tintUrgent: root.bar ? root.bar.urgent : Color.urgent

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
      : (root.level === "degraded" ? Color.warning : Color.accent)
    tooltipText: "Обходы: " + root.levelText()
    iconComponent: Component {
      StatusIcon {
        level: root.level
        busy: root.busy
        tuning: root.snap.zapret ? root.snap.zapret.testing === true : false
        vpnSelecting: root.snap.vpn ? root.snap.vpn.selecting === true : false
        size: Style.space(15)
        foreground: root.tintForeground
        accent: Color.accent
        urgent: root.tintUrgent
        warning: Color.warning
        muted: Color.muted
        cutout: Color.background
      }
    }
    onPressed: function() {
      // Правый клик — та же панель: действий без снапшота пока не делаем.
      root.toggle()
    }
  }

  AppPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    snapshot: root.snap
    onClosed: root.close()
    // settingsRequested уже переключил вкладку внутри; наружу — на будущее.
  }
}
