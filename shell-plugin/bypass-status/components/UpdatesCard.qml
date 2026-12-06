// Карточка обновлений из snapshot.updates.
//
// Три состояния: не проверялось / есть обновления / всё актуально · ЧЧ:ММ.
// Кнопка «Обновить всё» только отдаёт сигнал updateAll() — запуск делает
// страница/агент, здесь никаких действий и таймеров.
import QtQuick
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  property var updates: ({})

  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property color warning: Commons.Color.warning

  signal updateAll()

  readonly property string fontFamily: Style.font.family
  readonly property color dim: Qt.darker(root.foreground, 1.55)
  readonly property color hoverFill: Style.hoverFillFor(root.foreground, root.accent)

  readonly property var components: (root.updates && root.updates.components)
    ? root.updates.components : ({})
  readonly property var outdated: (root.updates && root.updates.outdated)
    ? root.updates.outdated : []
  readonly property bool checked: root.updates ? Number(root.updates.checked || 0) > 0 : false

  readonly property string statusText: {
    if (!root.checked) return "не проверялось"
    if (root.outdated.length > 0) return "есть обновления: " + root.outdated.join(", ")
    return "всё актуально · " + root.hhmm(root.updates.checked)
  }

  function hhmm(ts) {
    var date = new Date(Number(ts || 0) * 1000)
    var hh = date.getHours()
    var mm = date.getMinutes()
    if (isNaN(hh) || isNaN(mm)) return "—"
    return (hh < 10 ? "0" : "") + hh + ":" + (mm < 10 ? "0" : "") + mm
  }

  implicitHeight: column.implicitHeight
  implicitWidth: Style.space(200)

  Column {
    id: column
    width: parent.width
    spacing: Style.space(8)

    Text {
      width: parent.width
      text: root.statusText
      textFormat: Text.PlainText
      color: root.outdated.length > 0 ? root.warning : root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
      wrapMode: Text.WordWrap
    }

    Rectangle {
      id: button
      width: label.implicitWidth + Style.space(20)
      height: Style.space(26)
      radius: Style.cornerRadius > 0 ? Style.space(8) : 0
      color: hover.containsMouse ? root.hoverFill : "transparent"
      border.width: 1
      border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.55)

      Text {
        id: label
        anchors.centerIn: parent
        text: "Обновить всё"
        textFormat: Text.PlainText
        color: root.accent
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
      }

      MouseArea {
        id: hover
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: root.updateAll()
      }
    }
  }
}
