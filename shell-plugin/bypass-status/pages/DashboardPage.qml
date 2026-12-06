// Каркас главной страницы. Пока только карточки-заглушки: реальные данные
// (VPN, сервисы, обновления, журнал) подключаются в Ф1b-2. Здесь же видно
// rev и icon.level из снапшота — быстрый признак, что панель читает агента.
import QtQuick
import qs.Commons
import "../components"

Item {
  id: root

  property var snapshot: ({})

  readonly property string fontFamily: Style.font.family
  readonly property color dim: Qt.darker(Color.foreground, 1.55)

  readonly property var vpnState: (root.snapshot && root.snapshot.vpn
    && typeof root.snapshot.vpn === "object") ? root.snapshot.vpn : ({})
  readonly property var iconState: (root.snapshot && root.snapshot.icon
    && typeof root.snapshot.icon === "object") ? root.snapshot.icon : ({})
  readonly property string rev: (root.snapshot && root.snapshot.rev !== undefined
    && root.snapshot.rev !== null) ? String(root.snapshot.rev) : "—"
  readonly property string level: String(root.iconState.level || "unknown")
  readonly property bool agentSeen: root.rev !== "—" && Number(root.snapshot.rev || 0) > 0

  implicitHeight: column.implicitHeight

  Column {
    id: column
    width: parent.width
    spacing: Style.space(10)

    // Служебная строка: чем панель на самом деле дышит.
    Text {
      width: parent.width
      text: "rev " + root.rev + " · icon " + root.level
        + " · " + (root.agentSeen ? "агент отвечает" : "агента нет")
      textFormat: Text.PlainText
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
    }

    Card {
      width: parent.width
      title: "VPN"
      icon: "◆"
      foreground: Color.foreground
      accent: Color.accent
      urgent: Color.urgent

      Text {
        width: parent.width
        text: "Состояние: " + String(root.vpnState.state || "нет данных")
          + ". Сервер, прокси и аптайм — в Ф1b-2."
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }
    }

    Card {
      width: parent.width
      title: "Сервисы"
      icon: "▤"

      Text {
        width: parent.width
        text: "zapret, YouTube, Discord, DeepSeek и tg-ws — здесь будет список health.items."
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }
    }

    Card {
      width: parent.width
      title: "Обновления"
      icon: "↻"

      Text {
        width: parent.width
        text: "Версии компонентов и «Обновить всё» — в Ф1b-2."
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }
    }

    Card {
      width: parent.width
      title: "Журнал"
      icon: "≡"

      Text {
        width: parent.width
        text: "Что виджет сделал сам (activity) — в Ф1b-2."
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }
    }
  }
}
