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
  // Демо: правдоподобные профили/серверы вместо запросов к агенту.
  property var vpnPreview: null
  // Демо-данные Ф7b: конфиг Telegram и готовый отчёт panic.
  property var telegramPreview: null
  property var panicPreview: null
  // Демо: отчёт updates.update_all (клики карточки ничего не зовут).
  property var updatesPreviewResult: null
  // Демо-режим: DiagnoseCard не зовёт fix_action у агента.
  property bool preview: false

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
  readonly property var diagnose: (root.snap.diagnose && typeof root.snap.diagnose === "object")
    ? root.snap.diagnose : ({})
  readonly property var diagnoseItems: (root.diagnose.items
    && root.diagnose.items.length) ? root.diagnose.items : []

  readonly property string fontFamily: Style.font.family
  readonly property color fg: Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property color urgent: Commons.Color.urgent
  readonly property color dim: Qt.darker(root.fg, 1.55)

  readonly property string rev: root.hasAgent ? String(root.snap.rev) : "—"
  readonly property string level: String(root.iconState.level || "unknown")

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

    // --- Диагностика -----------------------------------------------------
    // Сверху, потому что это единственное место, где сказано «что не так».
    // Пока проблем нет — карточка не мозолит глаза (пустое состояние есть
    // внутри DiagnoseCard, но на главной оно не нужно).
    Card {
      width: parent.width
      visible: root.hasAgent && root.diagnoseItems.length > 0
      title: "Диагностика"
      icon: "⚑"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      DiagnoseCard {
        width: parent.width
        diagnose: root.diagnose
        preview: root.preview
        foreground: root.fg
        accent: root.accent
        warning: Commons.Color.warning
        urgent: root.urgent
        muted: Commons.Color.muted
      }
    }

    // --- VPN ------------------------------------------------------------
    VpnCard {
      width: parent.width
      visible: root.hasAgent
      vpn: root.vpn
      previewModel: root.vpnPreview
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent
      warning: Commons.Color.warning
      muted: Commons.Color.muted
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

    // --- Telegram --------------------------------------------------------
    // Готовый конфиг: SOCKS5 Xray или мост tg-ws, с копированием адреса.
    TelegramCard {
      width: parent.width
      visible: root.hasAgent || root.preview
      previewModel: root.telegramPreview
      foreground: root.fg
      accent: root.accent
      muted: Commons.Color.muted
      warning: Commons.Color.warning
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
        preview: root.preview
        previewResult: root.updatesPreviewResult
        foreground: root.fg
        accent: root.accent
        warning: Commons.Color.warning
        urgent: root.urgent
        muted: Commons.Color.muted
        onUpdateAll: root.updateAll()
      }
    }

    // --- Аварийное выключение -------------------------------------------
    // Внизу, отдельной карточкой: кнопка с подтверждением и отчёт по шагам.
    PanicButton {
      width: parent.width
      visible: root.hasAgent || root.preview
      previewModel: root.panicPreview
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent
      warning: Commons.Color.warning
      muted: Commons.Color.muted
    }
  }
}
