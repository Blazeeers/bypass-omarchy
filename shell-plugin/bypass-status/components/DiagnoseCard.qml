// Список проблем из snapshot.diagnose (Ф6b, план G3).
//
// Данные: diagnose.items[] — {id, severity: error|warn|info, title, detail,
// fix_action, fix_label, facts}. Все тексты берутся из пункта как есть, своих
// формулировок здесь нет: диагноз ставит core/diagnose.py, карточка только
// рисует и отдаёт кнопку.
//
// severity → цвет: error — urgent, warn — warning, info — muted (план 6.3).
// Кнопка есть только при непустом fix_action: жмём — Backend.invoke(action),
// агент сам решает, что делать. preview: true — кнопка не зовёт агента,
// только пишет демо-строку и сигнал fixRequested.
import QtQuick
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  property var diagnose: ({})
  // Демо: не звать Backend, действия только логировать.
  property bool preview: false

  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property color warning: Commons.Color.warning
  property color urgent: Commons.Color.urgent
  property color muted: Commons.Color.muted

  // Наружу: какой fix_action нажали (демо и будущие подтверждения).
  signal fixRequested(string action)

  // Что сейчас выполняется и чем это кончилось.
  property string busyAction: ""
  property string notice: ""
  property string failText: ""

  readonly property string fontFamily: Style.font.family
  readonly property color dim: Qt.darker(root.foreground, 1.55)
  readonly property color hairline: Qt.rgba(root.foreground.r, root.foreground.g,
                                            root.foreground.b, 0.12)
  readonly property var items: {
    var source = root.diagnose ? root.diagnose.items : null
    return Array.isArray(source) ? source : []
  }
  readonly property string level: String((root.diagnose && root.diagnose.level) || "unknown")

  implicitHeight: column.implicitHeight
  implicitWidth: Style.space(240)

  function severityColor(severity) {
    if (severity === "error") return root.urgent
    if (severity === "warn" || severity === "warning") return root.warning
    return root.muted
  }

  function severityGlyph(severity) {
    if (severity === "error") return "✕"
    if (severity === "warn" || severity === "warning") return "!"
    return "·"
  }

  function factsText(item) {
    var facts = (item && Array.isArray(item.facts)) ? item.facts : []
    var shown = []
    for (var i = 0; i < facts.length && i < 3; i++) {
      var text = String(facts[i] || "").trim()
      if (text !== "") shown.push(text)
    }
    return shown.join(" · ")
  }

  function activate(item) {
    if (!item) return
    var action = String(item.fix_action || "")
    if (action === "" || root.busyAction !== "") return
    var label = String(item.fix_label || action)
    root.failText = ""
    root.notice = ""
    if (root.preview) {
      root.notice = "демо: «" + label + "» не отправлено"
      root.fixRequested(action)
      return
    }
    root.busyAction = action
    Backend.invoke(action, {}, function(result, error) {
      root.busyAction = ""
      if (error) {
        root.failText = error
        return
      }
      if (result && result.ok === false) {
        root.failText = String(result.error || "действие не выполнено")
        return
      }
      root.notice = "выполнено: " + label
    })
  }

  Column {
    id: column
    width: parent.width
    spacing: Style.space(8)

    Text {
      width: parent.width
      visible: root.items.length === 0
      text: "проблем не найдено"
      textFormat: Text.PlainText
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.bodySmall
    }

    Repeater {
      model: root.items

      delegate: Column {
        id: entry
        required property var modelData
        width: column.width
        spacing: Style.space(3)

        readonly property string severity: String(entry.modelData.severity || "info")
        readonly property string action: String(entry.modelData.fix_action || "")
        readonly property string fixLabel: String(entry.modelData.fix_label || "")
        readonly property string facts: root.factsText(entry.modelData)
        readonly property bool busy: root.busyAction === entry.action && entry.action !== ""

        Row {
          id: head
          width: parent.width
          spacing: Style.space(6)

          Text {
            id: glyph
            text: root.severityGlyph(entry.severity)
            textFormat: Text.PlainText
            color: root.severityColor(entry.severity)
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            font.bold: true
            anchors.verticalCenter: parent.verticalCenter
          }

          Text {
            id: titleText
            width: Math.max(0, head.width - glyph.implicitWidth - head.spacing * 2
                              - (fixButton.visible ? fixButton.width : 0))
            text: String(entry.modelData.title || entry.modelData.id || "")
            textFormat: Text.PlainText
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            elide: Text.ElideRight
            anchors.verticalCenter: parent.verticalCenter
          }

          Rectangle {
            id: fixButton
            visible: entry.action !== "" && entry.fixLabel !== ""
            anchors.verticalCenter: parent.verticalCenter
            width: fixLabelText.implicitWidth + Style.space(14)
            height: Style.space(20)
            radius: Style.cornerRadius > 0 ? Style.space(6) : 0
            color: fixHover.containsMouse && !entry.busy
              ? Style.hoverFillFor(root.foreground, root.accent) : "transparent"
            border.width: 1
            border.color: Qt.rgba(root.foreground.r, root.foreground.g,
                                  root.foreground.b, 0.18)
            opacity: entry.busy ? 0.6 : 1

            Text {
              id: fixLabelText
              anchors.centerIn: parent
              text: entry.busy ? "работаю…" : entry.fixLabel
              textFormat: Text.PlainText
              color: root.accent
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            MouseArea {
              id: fixHover
              anchors.fill: parent
              enabled: !entry.busy && root.busyAction === ""
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onClicked: root.activate(entry.modelData)
            }
          }
        }

        Text {
          width: parent.width
          visible: text !== ""
          text: String(entry.modelData.detail || "")
          textFormat: Text.PlainText
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          wrapMode: Text.WordWrap
        }

        Text {
          width: parent.width
          visible: entry.facts !== ""
          text: entry.facts
          textFormat: Text.PlainText
          color: root.muted
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }
    }

    Text {
      width: parent.width
      visible: root.failText !== ""
      text: root.failText
      textFormat: Text.PlainText
      color: root.urgent
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Text {
      width: parent.width
      visible: root.notice !== ""
      text: root.notice
      textFormat: Text.PlainText
      color: root.muted
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }
  }
}
