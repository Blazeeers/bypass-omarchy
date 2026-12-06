// Заглушка вкладки настроек. Формы, тумблеры и маршруты — Ф1b-2/Ф5;
// сейчас важно, что вкладка переключается в том же окне и не теряет каркас.
import QtQuick
import qs.Commons
import qs.Commons as Commons
import "../components"

Item {
  id: root

  property var snapshot: ({})

  readonly property string fontFamily: Style.font.family
  readonly property color dim: Qt.darker(Commons.Color.foreground, 1.55)

  implicitHeight: column.implicitHeight

  Column {
    id: column
    width: parent.width
    spacing: Style.space(10)

    Card {
      width: parent.width
      title: "Настройки"
      icon: "⚙"
      foreground: Commons.Color.foreground
      accent: Commons.Color.accent
      urgent: Commons.Color.urgent

      Text {
        width: parent.width
        text: "Поведение, тема, проверки и компоненты появятся в следующих шагах Ф1."
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }
    }
  }
}
