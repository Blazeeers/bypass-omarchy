// Шапка панели: заголовок, строка состояния и кнопка обновлений.
//
// Подзаголовок считается из Backend.snapshot на месте: никаких таймеров,
// ничего не опрашивается. «N мин назад» обновится со следующим снапшотом —
// агент шлёт state по rev, так что этого достаточно.
//
// Настройки живут отдельной вкладкой, поэтому шестерёнки здесь нет: справа
// кнопка «проверить и установить обновления» — она лишь запускает фоновый
// юнит, результат появляется в подзаголовке на несколько секунд.
import QtQuick
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  property var snapshot: ({})

  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property color urgent: Commons.Color.urgent

  readonly property string fontFamily: Style.font.family
  readonly property color dim: Qt.darker(root.foreground, 1.55)
  readonly property color hoverFill: Style.hoverFillFor(root.foreground, root.accent)

  readonly property var iconState: (root.snapshot && root.snapshot.icon
    && typeof root.snapshot.icon === "object") ? root.snapshot.icon : ({})
  readonly property var vpnState: (root.snapshot && root.snapshot.vpn
    && typeof root.snapshot.vpn === "object") ? root.snapshot.vpn : ({})
  readonly property var healthState: (root.snapshot && root.snapshot.health
    && typeof root.snapshot.health === "object") ? root.snapshot.health : ({})
  //: Быстрый (5 с) локальный probe. Только отображение: ни RPC, ни действий.
  readonly property var livenessState: (root.snapshot && root.snapshot.liveness
    && typeof root.snapshot.liveness === "object") ? root.snapshot.liveness : ({})

  readonly property var updates: (root.snapshot && root.snapshot.updates
    && typeof root.snapshot.updates === "object") ? root.snapshot.updates : ({})
  readonly property int outdatedCount: (root.updates.outdated
    && typeof root.updates.outdated.length === "number")
    ? root.updates.outdated.length : 0

  //: Идёт запуск автообновления (сам процесс — в фоне, панель не ждёт).
  property bool updating: false
  //: Короткий итог запуска; несколько секунд заменяет подзаголовок.
  property string updateNote: ""

  readonly property bool hasAgent: root.snapshot !== null
    && root.snapshot !== undefined && Number(root.snapshot.rev || 0) > 0
  readonly property string level: String(root.iconState.level || "unknown")
  readonly property bool busy: root.iconState.busy === true

  readonly property string vpnText: {
    var state = String(root.vpnState.state || "")
    if (state === "on") return "VPN включён"
    if (state === "connecting" || state === "stopping") return "VPN переключается"
    if (state === "degraded") return "VPN работает с проблемами"
    if (root.vpnState.installed === false) return "VPN не установлен"
    if (state === "off" || state === "") return "VPN выключен"
    return "VPN: " + state
  }

  readonly property string healthText: {
    if (!root.hasAgent) return "нет связи с агентом"
    var checked = Number(root.healthState.checked || 0)
    if (checked <= 0) return "проверок ещё не было"
    if (root.healthState.stale === true) return "проверка устарела"
    var minutes = Math.floor((Date.now() / 1000 - checked) / 60)
    if (minutes <= 0) return "проверено только что"
    if (minutes < 60) return "проверено " + minutes + " мин назад"
    return "проверено " + Math.floor(minutes / 60) + " ч назад"
  }

  readonly property string livenessText: {
    if (!root.hasAgent) return ""
    var live = root.livenessState
    var vpn = String(live.vpn || "")
    if (vpn === "dead" && live.vpn_confident === true) {
      var recovery = (live.recovery && typeof live.recovery === "object")
        ? live.recovery : ({})
      var state = String(recovery.state || "")
      var note = String(recovery.note || "")
      if (state === "observe") return "локально: VPN не отвечает (только наблюдение)"
      if (state === "no_session") return "локально: VPN не отвечает (нет сессии — только наблюдение)"
      if ((state === "read-only" || state === "needs_privileges"
           || state === "blocked") && note !== "")
        return "локально: VPN не отвечает · " + note
      return "локально: VPN не отвечает"
    }
    if (String(live.zapret || "") === "failed") return "zapret: сбой (не выключение)"
    return ""
  }

  readonly property string subtitle: {
    if (!root.hasAgent) return "нет связи с агентом"
    var base = root.vpnText + " · " + root.healthText
    return root.livenessText !== "" ? base + " · " + root.livenessText : base
  }

  function runAutoUpdate() {
    if (root.updating) return
    root.updating = true
    root.updateNote = ""
    // ↻ — это проверка, а не установка: кнопка без подписи и без диалога не
    // имеет права менять код и перезапускать оболочку. Установка — явная
    // кнопка «Обновить всё» в разделе «Обновления».
    Backend.invoke("updates.check", { force: true }, function(result, error) {
      root.updating = false
      if (error) {
        root.updateNote = "не удалось проверить обновления"
      } else if (result && result.error) {
        root.updateNote = "нет ответа GitHub"
      } else {
        root.updateNote = "проверка обновлений выполнена"
      }
      noteTimer.restart()
    })
  }

  implicitHeight: Math.max(labels.implicitHeight, updateButton.height,
                           levelIcon.implicitHeight)

  // Итог запуска показываем вместо подзаголовка: высота шапки не меняется.
  Timer {
    id: noteTimer
    interval: 5000
    onTriggered: root.updateNote = ""
  }

  StatusIcon {
    id: levelIcon
    anchors.left: parent.left
    anchors.verticalCenter: parent.verticalCenter
    level: root.level
    busy: root.busy
    size: Style.space(24)
    foreground: root.foreground
    accent: root.accent
    urgent: root.urgent
    cutout: Commons.Color.background
  }

  Column {
    id: labels
    anchors.left: levelIcon.right
    anchors.leftMargin: Style.space(10)
    anchors.right: updateButton.left
    anchors.rightMargin: Style.space(8)
    anchors.verticalCenter: parent.verticalCenter
    spacing: Style.space(2)

    Text {
      width: parent.width
      text: "Обходы"
      textFormat: Text.PlainText
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.heading
      font.bold: true
      elide: Text.ElideRight
    }

    Text {
      width: parent.width
      text: root.updateNote !== "" ? root.updateNote : root.subtitle
      textFormat: Text.PlainText
      color: root.updateNote !== "" ? root.accent : root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
    }
  }

  Rectangle {
    id: updateButton
    anchors.right: parent.right
    anchors.verticalCenter: parent.verticalCenter
    width: Style.space(28)
    height: width
    radius: Style.cornerRadius > 0 ? Style.space(8) : 0
    color: updateHover.containsMouse ? root.hoverFill : "transparent"
    Behavior on color { ColorAnimation { duration: Style.duration(120) } }

    Text {
      id: updateIcon
      anchors.centerIn: parent
      text: "↻"
      textFormat: Text.PlainText
      color: (root.updating || root.outdatedCount > 0) ? root.accent : root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.iconLarge

      RotationAnimation on rotation {
        running: root.updating
        from: 0
        to: 360
        duration: 900
        loops: Animation.Infinite
        onStopped: updateIcon.rotation = 0
      }
    }

    MouseArea {
      id: updateHover
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: root.runAutoUpdate()
    }
  }
}
