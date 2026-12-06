// Главная страница v4: шесть карточек поверх Backend.snapshot.
//
// Всё, что здесь происходит, — чтение снапшота и отрисовка. Действий,
// таймеров лечения и запросов нет; кнопки-заглушки только показывают, где
// будут команды Ф2. При snapshot === null / без rev — честный скелетон.
import QtQuick
import qs.Commons
import qs.Commons as Commons
import "../components"

Item {
  id: root

  property var snapshot: ({})

  // Наружу: странице пока нечем управлять, сигналы готовы для Ф2/Ф7.
  signal action(string id)
  signal updateAll()

  readonly property var snap: (root.snapshot && typeof root.snapshot === "object")
    ? root.snapshot : ({})
  readonly property bool hasAgent: root.snapshot !== null && root.snapshot !== undefined
    && Number(root.snap.rev || 0) > 0

  readonly property var vpn: (root.snap.vpn && typeof root.snap.vpn === "object")
    ? root.snap.vpn : ({})
  readonly property var netmap: (root.snap.netmap && typeof root.snap.netmap === "object")
    ? root.snap.netmap : ({})
  readonly property var traffic: (root.snap.traffic && typeof root.snap.traffic === "object")
    ? root.snap.traffic : ({})
  readonly property var health: (root.snap.health && typeof root.snap.health === "object")
    ? root.snap.health : ({})
  readonly property var activity: (root.snap.activity && root.snap.activity.length)
    ? root.snap.activity : []
  readonly property var updates: (root.snap.updates && typeof root.snap.updates === "object")
    ? root.snap.updates : ({})
  readonly property var iconState: (root.snap.icon && typeof root.snap.icon === "object")
    ? root.snap.icon : ({})

  readonly property string fontFamily: Style.font.family
  readonly property color fg: Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property color urgent: Commons.Color.urgent
  readonly property color dim: Qt.darker(root.fg, 1.55)

  readonly property string rev: root.hasAgent ? String(root.snap.rev) : "—"
  readonly property string level: String(root.iconState.level || "unknown")

  readonly property string vpnStateText: {
    var state = String(root.vpn.state || "")
    if (state === "on") return "подключено"
    if (state === "connecting") return "подключается"
    if (state === "stopping") return "отключается"
    if (state === "degraded" || state === "partial") return "с проблемами"
    if (root.vpn.installed === false) return "не установлен"
    if (state === "off" || state === "" || state === "unknown") return "выключено"
    return state
  }
  readonly property string vpnMode: String(root.vpn.mode || "—")
  readonly property string vpnServer: {
    var value = String(root.vpn.node_name || root.vpn.server || root.vpn.profile_name || "")
    return value !== "" ? value : "не выбран"
  }
  readonly property string vpnUptime: root.formatUptime(root.vpn.uptime)

  function formatUptime(seconds) {
    var total = Number(seconds || 0)
    if (!(total > 0)) return ""
    var hours = Math.floor(total / 3600)
    var minutes = Math.floor((total % 3600) / 60)
    if (hours > 0) return hours + " ч" + (minutes > 0 ? " " + minutes + " мин" : "")
    if (minutes > 0) return minutes + " мин"
    return Math.floor(total) + " с"
  }

  implicitHeight: column.implicitHeight

  Column {
    id: column
    width: parent.width
    spacing: Style.space(10)

    // Служебная строка: чем панель на самом деле дышит.
    Text {
      width: parent.width
      text: "rev " + root.rev + " · icon " + root.level
        + " · " + (root.hasAgent ? "агент отвечает" : "агента нет")
      textFormat: Text.PlainText
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
    }

    Card {
      width: parent.width
      visible: !root.hasAgent
      title: "Нет данных"
      icon: "◆"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      Text {
        width: parent.width
        text: "Агент omavpn не отвечает. Карточки появятся, когда придёт первый снапшот."
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }
    }

    // --- VPN ------------------------------------------------------------
    Card {
      width: parent.width
      visible: root.hasAgent
      title: "VPN"
      icon: "◆"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      Text {
        width: parent.width
        text: root.vpnStateText + " · режим " + root.vpnMode
          + (root.vpnUptime !== "" ? " · " + root.vpnUptime : "")
        textFormat: Text.PlainText
        color: root.vpnStateText === "выключено" ? root.dim : root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }

      Text {
        width: parent.width
        text: "Сервер: " + root.vpnServer
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }

      // Кнопки-заглушки: команды появятся в Ф2.
      Row {
        width: parent.width
        spacing: Style.space(8)

        Repeater {
          model: ["Подключить", "Лучший сервер", "Проверить"]

          delegate: Rectangle {
            required property string modelData
            width: stubLabel.implicitWidth + Style.space(18)
            height: Style.space(24)
            radius: Style.cornerRadius > 0 ? Style.space(7) : 0
            color: "transparent"
            border.width: 1
            border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.18)

            Text {
              id: stubLabel
              anchors.centerIn: parent
              text: modelData
              textFormat: Text.PlainText
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }
        }
      }
    }

    // --- Сетевая карта ---------------------------------------------------
    Card {
      width: parent.width
      visible: root.hasAgent
      title: "Путь трафика"
      icon: "⇄"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      NetworkMap {
        width: parent.width
        netmap: root.netmap
        foreground: root.fg
        accent: root.accent
        warning: Commons.Color.warning
        urgent: root.urgent
        muted: Commons.Color.muted
      }
    }

    // --- Трафик ----------------------------------------------------------
    Card {
      width: parent.width
      visible: root.hasAgent
      title: "Трафик"
      icon: "↕"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      TrafficGraph {
        width: parent.width
        traffic: root.traffic
        foreground: root.fg
        accent: root.accent
        warning: Commons.Color.warning
        muted: Commons.Color.muted
      }
    }

    // --- Сервисы ---------------------------------------------------------
    Card {
      width: parent.width
      visible: root.hasAgent
      title: "Сервисы"
      icon: "▤"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      HealthList {
        width: parent.width
        health: root.health
        foreground: root.fg
        accent: root.accent
        onAction: function(id) { root.action(id) }
      }
    }

    // --- Журнал ----------------------------------------------------------
    Card {
      width: parent.width
      visible: root.hasAgent
      title: "Журнал"
      icon: "≡"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      ActivityList {
        width: parent.width
        activity: root.activity
        foreground: root.fg
        accent: root.accent
        muted: Commons.Color.muted
      }
    }

    // --- Обновления ------------------------------------------------------
    Card {
      width: parent.width
      visible: root.hasAgent
      title: "Обновления"
      icon: "↻"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      UpdatesCard {
        width: parent.width
        updates: root.updates
        foreground: root.fg
        accent: root.accent
        warning: Commons.Color.warning
        onUpdateAll: root.updateAll()
      }
    }
  }
}
