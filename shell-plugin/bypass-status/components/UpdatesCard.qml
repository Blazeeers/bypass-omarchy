// Карточка обновлений (Ф7b): проверка, установка и честный отчёт.
//
// Данные — snapshot.updates (кэш `updates.get`). Кнопка «Проверить» зовёт
// `updates.check {force:true}`, «Обновить всё» — `updates.update_all`;
// результат установки показывается как updated / failed / rolled_back.
// Пока данных нет — «не проверялось»; ошибка сети — «нет ответа GitHub»,
// а не ложное «всё актуально».
//
// `preview` — демо-режим: клики ничего не зовут, показывают образец отчёта.
pragma ComponentBehavior: Bound

import QtQuick
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  property var updates: ({})
  property bool preview: false
  // Демо: готовый ответ updates.update_all.
  property var previewResult: null

  property color foreground: Commons.Color.foreground
  property color accent: Commons.Color.accent
  property color warning: Commons.Color.warning
  property color urgent: Commons.Color.urgent
  property color muted: Commons.Color.muted

  signal updateAll()

  // Результат проверки поверх snapshot: карточка обновляет себя без ожидания
  // следующего события state.
  property var localUpdates: null
  property bool checkBusy: false
  property bool updateBusy: false
  // Какой компонент обновляется сейчас: блокирует повторный клик.
  property string updatingComponent: ""
  property var lastResult: null
  property string note: ""

  readonly property string fontFamily: Style.font.family
  readonly property color dim: Qt.darker(root.foreground, 1.55)
  readonly property color hoverFill: Style.hoverFillFor(root.foreground, root.accent)

  readonly property var current: root.localUpdates !== null ? root.localUpdates
    : (root.updates || {})
  readonly property var components: (root.current && root.current.components
    && typeof root.current.components === "object") ? root.current.components : ({})
  readonly property var program: (root.current && root.current.program
    && typeof root.current.program === "object") ? root.current.program : ({})
  readonly property var outdated: (root.current && Array.isArray(root.current.outdated))
    ? root.current.outdated : []
  readonly property real checkedTs: Number(root.current ? root.current.checked || 0 : 0)
  readonly property bool checked: root.checkedTs > 0
  readonly property string dataError: String(root.current ? root.current.error || "" : "")
  readonly property bool busy: root.checkBusy || root.updateBusy
    || root.updatingComponent !== ""
  readonly property var componentOrder: ["zapret", "tgws", "xray-core"]

  readonly property string statusText: {
    if (root.checkBusy) return "проверяю…"
    if (root.updateBusy || root.updatingComponent !== "") return "обновляю…"
    if (root.dataError !== "" && root.outdated.length === 0)
      return "проверка не удалась: " + root.dataError
    if (!root.checked) return "не проверялось"
    if (root.outdated.length > 0) return "есть обновления: " + root.outdated.join(", ")
    return "всё актуально · " + root.hhmm(root.checkedTs)
  }

  readonly property string resultText: {
    var report = root.lastResult
    if (!report || typeof report !== "object") return ""
    var parts = []
    if (report.deferred === true)
      parts.push("обновление отложено: установщик открыт в терминале")
    if (Array.isArray(report.updated) && report.updated.length > 0)
      parts.push("обновлено: " + report.updated.join(", "))
    if (Array.isArray(report.failed) && report.failed.length > 0)
      parts.push("не удалось: " + report.failed.join(", "))
    if (Array.isArray(report.rolled_back) && report.rolled_back.length > 0)
      parts.push("откат: " + report.rolled_back.join(", "))
    if (Array.isArray(report.messages)) {
      for (var i = 0; i < report.messages.length; i++) {
        var message = String(report.messages[i] || "")
        if (message !== "") parts.push(message)
      }
    }
    if (report.errors && typeof report.errors === "object") {
      for (var key in report.errors) parts.push(key + ": " + String(report.errors[key]))
    }
    if (Array.isArray(report.notes)) {
      for (var n = 0; n < report.notes.length; n++) {
        var note = String(report.notes[n] || "")
        if (note !== "" && parts.indexOf(note) < 0) parts.push(note)
      }
    }
    if (report.manual === true) parts.push("нужен ручной шаг")
    if (parts.length === 0) return report.ok === false
      ? "не удалось (подробностей нет)" : "обновлять нечего"
    if (report.ok === false) return "не удалось · " + parts.join(" · ")
    return parts.join(" · ")
  }

  function hhmm(ts) {
    var date = new Date(Number(ts || 0) * 1000)
    var hh = date.getHours()
    var mm = date.getMinutes()
    if (isNaN(hh) || isNaN(mm)) return "—"
    return (hh < 10 ? "0" : "") + hh + ":" + (mm < 10 ? "0" : "") + mm
  }

  function componentLabel(name) {
    if (name === "zapret") return "Zapret"
    if (name === "tgws") return "tg-ws-proxy"
    if (name === "xray-core") return "Xray-core"
    return String(name)
  }

  function versionText(row, outdatedFlag) {
    if (!row || typeof row !== "object") return "версия неизвестна"
    var installed = String(row.installed || "")
    var latest = String(row.latest || "")
    if (installed === "" && latest === "") return "версия неизвестна"
    if (outdatedFlag && latest !== "") return (installed !== "" ? installed : "?")
      + " → " + latest
    return installed !== "" ? installed : "версия неизвестна"
  }

  // --- действия ---------------------------------------------------------
  function runCheck() {
    if (root.busy) return
    root.lastResult = null
    root.note = ""
    if (root.preview) {
      root.localUpdates = {
        checked: Date.now() / 1000,
        outdated: root.outdated,
        components: root.components,
        program: root.program,
        error: "", cached: false
      }
      root.note = "демо: проверка не выполнялась, показан образец"
      return
    }
    root.checkBusy = true
    Backend.invoke("updates.check", { force: true }, function(result, error) {
      root.checkBusy = false
      if (error) {
        root.note = error
        return
      }
      if (!result || typeof result !== "object") {
        root.note = "агент не вернул результат проверки"
        return
      }
      root.localUpdates = result
      if (String(result.error || "") !== "")
        root.note = "нет ответа GitHub: " + String(result.error)
    })
  }

  function runUpdateAll() {
    if (root.busy) return
    root.updateAll()
    root.note = ""
    if (root.preview) {
      root.lastResult = root.previewResult !== null && root.previewResult !== undefined
        ? root.previewResult
        : { ok: true, updated: root.outdated, failed: [], rolled_back: [], errors: {} }
      root.note = "демо: обновление не выполнялось, показан образец отчёта"
      return
    }
    root.updateBusy = true
    Backend.invoke("updates.update_all", {}, function(result, error) {
      root.updateBusy = false
      if (error) {
        root.note = error
        return
      }
      if (!result || typeof result !== "object") {
        root.note = "агент не вернул отчёт об обновлении"
        return
      }
      root.lastResult = result
      // Свежая сводка: cache записан самой проверкой внутри update_all.
      Backend.invoke("updates.get", {}, function(cached, cachedError) {
        if (!cachedError && cached && typeof cached === "object") {
          root.localUpdates = cached
        }
      })
    })
  }

  function runComponent(name) {
    var component = String(name || "")
    if (component === "" || root.busy) return
    root.lastResult = null
    root.note = ""
    if (root.preview) {
      root.lastResult = root.previewResult !== null && root.previewResult !== undefined
        ? root.previewResult
        : { ok: true, updated: [component], failed: [], rolled_back: [], errors: {} }
      root.note = "демо: обновление не выполнялось, показан образец отчёта"
      return
    }
    root.updatingComponent = component
    Backend.invoke("updates.update_component", { name: component },
      function(result, error) {
        root.updatingComponent = ""
        if (error) {
          root.note = error
          return
        }
        if (!result || typeof result !== "object") {
          root.note = "агент не вернул отчёт об обновлении"
          return
        }
        root.lastResult = result
        Backend.invoke("updates.get", {}, function(cached, cachedError) {
          if (!cachedError && cached && typeof cached === "object") {
            root.localUpdates = cached
          }
        })
      })
  }

  // --- кнопка -----------------------------------------------------------
  component RowAction: Item {
    id: rowAction
    property string label: ""
    property bool active: false
    property color tone: root.warning
    signal activated()

    implicitWidth: Style.space(64)
    implicitHeight: Style.space(16)

    Text {
      anchors.fill: parent
      text: rowAction.label
      textFormat: Text.PlainText
      color: rowAction.tone
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      elide: Text.ElideRight
    }

    MouseArea {
      anchors.fill: parent
      enabled: rowAction.active
      hoverEnabled: true
      cursorShape: rowAction.active ? Qt.PointingHandCursor : Qt.ArrowCursor
      onClicked: rowAction.activated()
    }
  }

  component ButtonPill: Rectangle {
    id: pill
    property string label: ""
    property bool primary: false
    property bool usable: true
    property color foreground: Commons.Color.foreground
    property color accent: Commons.Color.accent
    property string fontFamily: Style.font.family
    signal activated()

    width: pillLabel.implicitWidth + Style.space(16)
    height: Style.space(26)
    radius: Style.cornerRadius > 0 ? Style.space(7) : 0
    opacity: pill.usable ? 1 : 0.5
    color: pill.primary
      ? Style.selectedFillFor(pill.foreground, pill.accent)
      : (pillHover.containsMouse && pill.usable
         ? Style.hoverFillFor(pill.foreground, pill.accent) : "transparent")
    border.width: pill.primary ? 0 : 1
    border.color: Qt.rgba(pill.accent.r, pill.accent.g, pill.accent.b, 0.5)

    Behavior on color { ColorAnimation { duration: Style.duration(120) } }

    Text {
      id: pillLabel
      anchors.centerIn: parent
      text: pill.label
      textFormat: Text.PlainText
      color: pill.primary ? pill.accent : pill.foreground
      font.family: pill.fontFamily
      font.pixelSize: Style.font.bodySmall
      font.bold: pill.primary
    }

    MouseArea {
      id: pillHover
      anchors.fill: parent
      enabled: pill.usable
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      onClicked: pill.activated()
    }
  }

  // --- содержимое -------------------------------------------------------
  implicitHeight: column.implicitHeight
  implicitWidth: Style.space(200)

  Column {
    id: column
    width: parent.width
    spacing: Style.space(6)

    Row {
      width: parent.width
      spacing: Style.space(6)

      Text {
        width: Math.max(0, parent.width - spinner.width - parent.spacing)
        text: root.statusText
        textFormat: Text.PlainText
        color: (root.outdated.length > 0 || root.dataError !== "")
          ? root.warning : root.foreground
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }

      Rectangle {
        id: spinner
        visible: root.busy
        width: Style.space(11)
        height: Style.space(11)
        radius: width / 2
        color: "transparent"
        border.width: Math.max(1, Style.space(1.5))
        border.color: Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.25)

        Rectangle {
          width: Math.max(2, Style.space(2))
          height: Math.max(2, Style.space(2))
          radius: width / 2
          color: root.accent
          anchors.top: parent.top
          anchors.horizontalCenter: parent.horizontalCenter
          anchors.topMargin: -1
        }

        RotationAnimator on rotation {
          from: 0
          to: 360
          duration: 900
          loops: Animation.Infinite
          running: root.busy
        }
      }
    }

    // --- компоненты и программа --------------------------------------
    Column {
      width: parent.width
      spacing: Style.space(2)
      visible: root.checked || root.program.installed !== undefined

      Repeater {
        model: root.componentOrder

        delegate: Row {
          id: row
          required property var modelData
          required property int index
          width: parent.width
          spacing: Style.space(6)
          readonly property var info: root.components[row.modelData] || ({})
          readonly property bool stale: info.outdated === true

          Text {
            width: Style.space(82)
            text: root.componentLabel(row.modelData)
            textFormat: Text.PlainText
            color: row.stale ? root.warning : root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            elide: Text.ElideRight
          }

          Text {
            width: Math.max(0, row.width - Style.space(82) - Style.space(64)
              - row.spacing * 2)
            text: root.versionText(row.info, row.stale)
            textFormat: Text.PlainText
            color: row.stale ? root.warning : root.muted
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            elide: Text.ElideRight
          }

          RowAction {
            label: root.updatingComponent === row.modelData ? "обновляю…"
              : (row.stale ? "обновить"
                 : (row.info.installed ? "актуально" : ""))
            active: row.stale && !root.busy
            tone: row.stale ? root.warning : root.muted
            onActivated: root.runComponent(row.modelData)
          }
        }
      }

      Row {
        width: parent.width
        spacing: Style.space(6)
        visible: root.program !== undefined && root.program.installed !== undefined

        Text {
          width: Style.space(82)
          text: String(root.program.label || "omavpn")
          textFormat: Text.PlainText
          color: root.program.outdated === true ? root.warning : root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }

        Text {
          width: Math.max(0, parent.width - Style.space(82) - Style.space(64)
            - parent.spacing * 2)
          text: root.versionText(root.program, root.program.outdated === true)
          textFormat: Text.PlainText
          color: root.program.outdated === true ? root.warning : root.muted
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }

        RowAction {
          label: root.updatingComponent === "program" ? "обновляю…"
            : (root.program.outdated === true ? "обновить"
               : (root.program.installed ? "актуально" : ""))
          active: root.program.outdated === true && !root.busy
          tone: root.program.outdated === true ? root.warning : root.muted
          onActivated: root.runComponent("program")
        }
      }
    }

    Row {
      spacing: Style.space(8)

      ButtonPill {
        label: root.checkBusy ? "проверяю…" : "Проверить"
        usable: !root.busy
        foreground: root.foreground
        accent: root.accent
        fontFamily: root.fontFamily
        onActivated: root.runCheck()
      }

      ButtonPill {
        label: root.updateBusy ? "обновляю…" : "Обновить всё"
        primary: true
        usable: !root.busy
        foreground: root.foreground
        accent: root.accent
        fontFamily: root.fontFamily
        onActivated: root.runUpdateAll()
      }
    }

    Text {
      width: parent.width
      visible: root.lastResult !== null
      text: root.resultText
      textFormat: Text.PlainText
      color: (root.lastResult && root.lastResult.ok === false) ? root.urgent : root.foreground
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    Text {
      width: parent.width
      visible: root.note !== ""
      text: root.note
      textFormat: Text.PlainText
      color: root.muted
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }
  }
}
