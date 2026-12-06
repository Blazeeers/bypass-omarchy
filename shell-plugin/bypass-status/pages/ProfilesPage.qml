pragma ComponentBehavior: Bound

// Вкладка «Профили» (Ф3b): шаблоны, список профилей, включение/снятие.
//
// Данные — profile.template (без id отдаёт все 10 шаблонов) и profile.list;
// действия — profile.create/update/delete, а apply/remove живут в
// ProfileCard. Своих таймеров и опросов нет: страница спрашивает список при
// открытии и после каждого изменения.
//
// previewModel — демо-режим: {templates, profiles} подставляются вместо
// invoke, правки меняют только локальный список. Ни агента, ни маршрутов
// демо не трогает.
import QtQuick
import QtQuick.Controls
import qs.Commons
import qs.Commons as Commons
import "../components"

Item {
  id: root

  // { templates: [...], profiles: [...] } — демо вместо агента.
  property var previewModel: null

  property var templates: []
  property var profiles: []
  // id шаблона, который сейчас создаётся ("" — ничего не в работе).
  property var templateBusy: ""
  property bool loading: false
  property string loadError: ""
  property string notice: ""

  // Удаление и правка — по одному за раз, с явным подтверждением.
  property string pendingDelete: ""
  property bool deleteBusy: false
  property string editId: ""
  property string editName: ""
  property string editPath: "direct"
  property string editDomains: ""
  property string editError: ""
  property bool editBusy: false

  readonly property bool preview: root.previewModel !== null
    && root.previewModel !== undefined && typeof root.previewModel === "object"
  readonly property int enabledCount: root.countEnabled()
  readonly property int processOnlyCount: root.countProcessOnly()
  readonly property bool actionLocked: root.editId !== "" || root.pendingDelete !== ""
    || root.deleteBusy || root.editBusy || root.templateBusy !== ""

  readonly property string fontFamily: Style.font.family
  readonly property color fg: Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property color urgent: Commons.Color.urgent
  readonly property color warning: Commons.Color.warning
  readonly property color muted: Commons.Color.muted
  readonly property color dim: Qt.darker(root.fg, 1.55)
  readonly property color hairline: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.12)

  readonly property string summary: {
    if (root.loading) return "загружаю…"
    if (root.profiles.length === 0) return "профилей нет"
    var text = root.profiles.length + " " + root.plural(root.profiles.length)
    if (root.enabledCount > 0) text += " · включено " + root.enabledCount
    if (root.processOnlyCount > 0) text += " · " + root.processOnlyCount
      + " " + (root.processOnlyCount === 1 ? "требует" : "требуют") + " процессных правил"
    return text
  }

  implicitHeight: column.implicitHeight

  // --- служебные --------------------------------------------------------
  function plural(count) {
    var m10 = count % 10
    var m100 = count % 100
    if (m10 === 1 && m100 !== 11) return "профиль"
    if (m10 >= 2 && m10 <= 4 && !(m100 >= 12 && m100 <= 14)) return "профиля"
    return "профилей"
  }

  function countEnabled() {
    var count = 0
    for (let i = 0; i < root.profiles.length; i++) {
      if (root.profiles[i] && root.profiles[i].enabled === true) count += 1
    }
    return count
  }

  function countProcessOnly() {
    var count = 0
    for (let i = 0; i < root.profiles.length; i++) {
      if (root.profiles[i] && root.profiles[i].process_only === true) count += 1
    }
    return count
  }

  function findProfile(id) {
    for (let i = 0; i < root.profiles.length; i++) {
      if (String(root.profiles[i].id || "") === String(id)) return root.profiles[i]
    }
    return null
  }

  function nameOf(id) {
    var item = root.findProfile(id)
    return item ? String(item.name || id) : String(id)
  }

  function withChanges(changes) {
    var list = []
    for (let i = 0; i < root.profiles.length; i++) {
      let source = root.profiles[i]
      let copy = {}
      for (const key in source) copy[key] = source[key]
      if (changes[String(copy.id)] !== undefined) {
        let patch = changes[String(copy.id)]
        for (const key in patch) copy[key] = patch[key]
      }
      list.push(copy)
    }
    return list
  }

  function parseDomains(text) {
    var parts = String(text || "").split(",")
    var result = []
    for (let i = 0; i < parts.length; i++) {
      let domain = parts[i].trim().toLowerCase()
      if (domain !== "" && result.indexOf(domain) < 0) result.push(domain)
    }
    return result
  }

  // --- загрузка ---------------------------------------------------------
  function load() {
    root.loadError = ""
    if (root.preview) {
      root.loadPreview()
      return
    }
    root.loading = true
    Backend.invoke("profile.template", {}, function(result, error) {
      if (error) root.loadError = error
      else if (result && result.ok === false) {
        root.loadError = String(result.error || "шаблоны не получены")
      } else if (result && Array.isArray(result.templates)) root.templates = result.templates
      root.loadProfiles()
    })
  }

  function loadProfiles() {
    if (root.preview) {
      root.loadPreview()
      return
    }
    root.loading = true
    Backend.invoke("profile.list", {}, function(result, error) {
      root.loading = false
      if (error) {
        root.loadError = error
        return
      }
      if (result && result.ok === false) {
        root.loadError = String(result.error || "профили не получены")
        return
      }
      root.profiles = (result && Array.isArray(result.profiles)) ? result.profiles : []
    })
  }

  function loadPreview() {
    var model = root.previewModel || ({})
    root.templates = Array.isArray(model.templates) ? model.templates : []
    root.profiles = Array.isArray(model.profiles) ? model.profiles : []
    root.loading = false
    console.log("ProfilesPage preview: profiles=" + root.profiles.length
      + " process_only=" + root.processOnlyCount + " templates=" + root.templates.length)
  }

  // --- создание ---------------------------------------------------------
  function createFromTemplate(tpl) {
    if (root.loading || root.actionLocked) return
    var templateId = String(tpl.id || "")
    if (templateId === "") return
    root.notice = ""
    root.loadError = ""
    if (root.preview) {
      let used = {}
      for (let i = 0; i < root.profiles.length; i++) used[String(root.profiles[i].id)] = true
      let id = templateId
      let suffix = 1
      while (used[id]) {
        suffix += 1
        id = templateId + "-" + suffix
      }
      let list = root.profiles.slice()
      list.push({
        id: id,
        name: String(tpl.name || templateId),
        kind: String(tpl.kind || "game"),
        path: String(tpl.path || "direct"),
        domains: Array.isArray(tpl.domains) ? tpl.domains.slice() : [],
        process_only: tpl.process_only === true,
        builtin: true,
        enabled: false
      })
      root.profiles = list
      root.notice = "демо: профиль «" + String(tpl.name || templateId) + "» добавлен"
      return
    }
    root.templateBusy = templateId
    Backend.invoke("profile.create",
      { template: templateId, name: String(tpl.name || templateId) },
      function(result, error) {
        root.templateBusy = ""
        if (error) {
          root.loadError = error
          return
        }
        if (result && result.ok === false) {
          root.loadError = String(result.error || "профиль не создан")
          return
        }
        var name = (result && result.profile && result.profile.name)
          ? String(result.profile.name) : String(tpl.name || templateId)
        root.notice = "профиль «" + name + "» создан — включите его тумблером"
        root.loadProfiles()
      })
  }

  // --- включение --------------------------------------------------------
  function onToggled(id, enabled) {
    root.notice = enabled
      ? "«" + root.nameOf(id) + "» включён — домены уведены на его маршрут"
      : "«" + root.nameOf(id) + "» выключен — маршруты профиля сняты"
    if (!root.preview) {
      root.loadProfiles()
      return
    }
    var patch = {}
    patch[String(id)] = { enabled: enabled }
    root.profiles = root.withChanges(patch)
  }

  // --- удаление ---------------------------------------------------------
  function requestDelete(id) {
    root.editId = ""
    root.editError = ""
    root.pendingDelete = String(id)
  }

  function confirmDelete() {
    var id = root.pendingDelete
    if (id === "" || root.deleteBusy) return
    root.loadError = ""
    if (root.preview) {
      let list = []
      for (let i = 0; i < root.profiles.length; i++) {
        if (String(root.profiles[i].id) !== id) list.push(root.profiles[i])
      }
      root.profiles = list
      root.pendingDelete = ""
      root.notice = "демо: профиль «" + root.nameOf(id) + "» удалён"
      return
    }
    root.deleteBusy = true
    Backend.invoke("profile.delete", { id: id }, function(result, error) {
      root.deleteBusy = false
      if (error) {
        root.loadError = error
        return
      }
      if (result && result.ok === false) {
        root.loadError = String(result.error || "профиль не удалён")
        return
      }
      root.pendingDelete = ""
      root.notice = "профиль «" + root.nameOf(id) + "» удалён"
      root.loadProfiles()
    })
  }

  // --- правка -----------------------------------------------------------
  function startEdit(id) {
    var item = root.findProfile(id)
    if (!item) return
    root.pendingDelete = ""
    root.editId = String(id)
    root.editName = String(item.name || "")
    root.editPath = String(item.path || "direct")
    root.editDomains = (Array.isArray(item.domains) ? item.domains : []).join(", ")
    root.editError = ""
  }

  function cancelEdit() {
    root.editId = ""
    root.editError = ""
  }

  function saveEdit() {
    var id = root.editId
    if (id === "" || root.editBusy) return
    var name = root.editName.trim()
    if (name === "") {
      root.editError = "имя профиля не должно быть пустым"
      return
    }
    var domains = root.parseDomains(root.editDomains)
    root.editError = ""
    if (root.preview) {
      let patch = {}
      patch[id] = { name: name, path: root.editPath, domains: domains }
      root.profiles = root.withChanges(patch)
      root.notice = "демо: профиль «" + name + "» сохранён"
      root.editId = ""
      return
    }
    root.editBusy = true
    Backend.invoke("profile.update",
      { id: id, name: name, path: root.editPath, domains: domains },
      function(result, error) {
        root.editBusy = false
        if (error) {
          root.editError = error
          return
        }
        if (result && result.ok === false) {
          let code = String(result.error || "")
          root.editError = code === "profile_active"
            ? "сначала выключите профиль: его маршруты сейчас активны"
            : (code !== "" ? code : "профиль не сохранён")
          return
        }
        root.editId = ""
        root.notice = "профиль «" + name + "» сохранён"
        root.loadProfiles()
      })
  }

  Component.onCompleted: root.load()

  // Агент поднимается не мгновенно: первый запрос может упасть «недоступен».
  // Как только соединение появилось — один раз перечитываем список.
  Connections {
    target: Backend

    function onConnectedChanged() {
      if (!Backend.connected || root.preview || root.loading) return
      if (root.actionLocked) return
      root.load()
    }
  }

  // --- оформление -------------------------------------------------------
  Column {
    id: column
    width: parent.width
    spacing: Style.space(10)

    Item {
      width: parent.width
      height: Style.space(24)

      Text {
        id: heading
        anchors.left: parent.left
        anchors.verticalCenter: parent.verticalCenter
        text: "Профили"
        textFormat: Text.PlainText
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.title
        font.bold: true
      }

      Text {
        anchors.left: heading.right
        anchors.leftMargin: Style.space(8)
        anchors.verticalCenter: parent.verticalCenter
        text: root.summary
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }

      Text {
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        text: "обновить"
        textFormat: Text.PlainText
        color: reloadHover.containsMouse ? root.accent : root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption

        MouseArea {
          id: reloadHover
          anchors.fill: parent
          hoverEnabled: true
          enabled: !root.loading
          cursorShape: Qt.PointingHandCursor
          onClicked: root.load()
        }
      }
    }

    Text {
      width: parent.width
      visible: root.loadError !== ""
      text: root.loadError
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
      color: root.accent
      font.family: root.fontFamily
      font.pixelSize: Style.font.caption
      wrapMode: Text.WordWrap
    }

    // --- шаблоны --------------------------------------------------------
    Card {
      width: parent.width
      title: "Шаблоны"
      icon: "＋"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      Text {
        width: parent.width
        text: "Клик по шаблону добавляет профиль с его доменами; включается он тумблером."
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
      }

      Flow {
        width: parent.width
        spacing: Style.space(6)
        visible: root.templates.length > 0

        Repeater {
          model: root.templates

          delegate: Rectangle {
            id: chip
            required property var modelData
            readonly property bool pending: String(root.templateBusy)
              === String(chip.modelData.id)
            readonly property bool unsupported: chip.modelData.process_only === true
            width: chipLabel.implicitWidth + Style.space(16)
            height: Style.space(22)
            radius: Style.cornerRadius > 0 ? Style.space(6) : 0
            color: chipHover.containsMouse && !root.actionLocked
              ? Style.hoverFillFor(root.fg, root.accent) : "transparent"
            border.width: 1
            border.color: chip.pending
              ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.75) : root.hairline
            opacity: root.actionLocked && !chip.pending ? 0.55 : 1

            Text {
              id: chipLabel
              anchors.centerIn: parent
              text: (chip.unsupported ? "◌ " : "＋ ")
                + String(chip.modelData.name || chip.modelData.id)
              textFormat: Text.PlainText
              color: chip.pending ? root.accent : (chip.unsupported ? root.dim : root.fg)
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            MouseArea {
              id: chipHover
              anchors.fill: parent
              hoverEnabled: true
              enabled: !root.actionLocked && !root.loading
              cursorShape: Qt.PointingHandCursor
              onClicked: root.createFromTemplate(chip.modelData)
            }
          }
        }
      }

      Text {
        width: parent.width
        visible: root.templates.length === 0 && !root.loading
        text: "шаблоны не загружены"
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
      }

      Text {
        width: parent.width
        visible: root.loading
        text: "загружаю шаблоны…"
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
      }
    }

    // --- подтверждение удаления -----------------------------------------
    Card {
      width: parent.width
      visible: root.pendingDelete !== ""
      title: "Удалить профиль?"
      icon: "!"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      Text {
        width: parent.width
        text: "«" + root.nameOf(root.pendingDelete) + "» исчезнет из списка, "
          + "а его маршруты будут сняты. Ручные правила на те же домены останутся."
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }

      Row {
        spacing: Style.space(10)

        Text {
          text: root.deleteBusy ? "удаляю…" : "удалить"
          textFormat: Text.PlainText
          color: root.deleteBusy ? root.dim : root.urgent
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
          font.bold: true

          MouseArea {
            anchors.fill: parent
            enabled: !root.deleteBusy
            cursorShape: Qt.PointingHandCursor
            onClicked: root.confirmDelete()
          }
        }

        Text {
          text: "отмена"
          textFormat: Text.PlainText
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall

          MouseArea {
            anchors.fill: parent
            enabled: !root.deleteBusy
            cursorShape: Qt.PointingHandCursor
            onClicked: root.pendingDelete = ""
          }
        }
      }
    }

    // --- правка ---------------------------------------------------------
    Card {
      width: parent.width
      visible: root.editId !== ""
      title: "Правка профиля"
      icon: "✎"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      Text {
        width: parent.width
        text: "имя"
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      TextField {
        id: nameField
        width: parent.width
        text: root.editName
        placeholderText: "Имя профиля"
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        selectByMouse: true
        background: Rectangle {
          color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.06)
          border.width: 1
          border.color: nameField.activeFocus
            ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.70) : root.hairline
          radius: Style.cornerRadius > 0 ? Style.space(6) : 0
        }
        onTextEdited: root.editName = nameField.text
      }

      Text {
        width: parent.width
        text: "маршрут"
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      Row {
        spacing: Style.space(6)

        Repeater {
          model: [{ id: "direct", label: "напрямую" }, { id: "proxy", label: "через туннель" }]

          delegate: Rectangle {
            id: pathChip
            required property var modelData
            readonly property bool current: root.editPath === String(pathChip.modelData.id)
            width: pathLabel.implicitWidth + Style.space(16)
            height: Style.space(22)
            radius: Style.cornerRadius > 0 ? Style.space(6) : 0
            color: pathChip.current
              ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.18) : "transparent"
            border.width: 1
            border.color: pathChip.current
              ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.75) : root.hairline

            Text {
              id: pathLabel
              anchors.centerIn: parent
              text: String(pathChip.modelData.label)
              textFormat: Text.PlainText
              color: pathChip.current ? root.accent : root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }

            MouseArea {
              anchors.fill: parent
              cursorShape: Qt.PointingHandCursor
              onClicked: root.editPath = String(pathChip.modelData.id)
            }
          }
        }
      }

      Text {
        width: parent.width
        text: "домены через запятую"
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
      }

      TextField {
        id: domainsField
        width: parent.width
        text: root.editDomains
        placeholderText: "example.com, cdn.example.com"
        color: root.fg
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        selectByMouse: true
        background: Rectangle {
          color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.06)
          border.width: 1
          border.color: domainsField.activeFocus
            ? Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.70) : root.hairline
          radius: Style.cornerRadius > 0 ? Style.space(6) : 0
        }
        onTextEdited: root.editDomains = domainsField.text
      }

      Text {
        width: parent.width
        visible: root.editError !== ""
        text: root.editError
        textFormat: Text.PlainText
        color: root.urgent
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        wrapMode: Text.WordWrap
      }

      Row {
        spacing: Style.space(10)

        Text {
          text: root.editBusy ? "сохраняю…" : "сохранить"
          textFormat: Text.PlainText
          color: root.editBusy ? root.dim : root.accent
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
          font.bold: true

          MouseArea {
            anchors.fill: parent
            enabled: !root.editBusy
            cursorShape: Qt.PointingHandCursor
            onClicked: root.saveEdit()
          }
        }

        Text {
          text: "отмена"
          textFormat: Text.PlainText
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall

          MouseArea {
            anchors.fill: parent
            enabled: !root.editBusy
            cursorShape: Qt.PointingHandCursor
            onClicked: root.cancelEdit()
          }
        }
      }
    }

    // --- список ---------------------------------------------------------
    Card {
      width: parent.width
      visible: root.profiles.length === 0 && !root.loading
      title: "Профилей нет"
      icon: "◇"
      foreground: root.fg
      accent: root.accent
      urgent: root.urgent

      Text {
        width: parent.width
        text: "Добавьте профиль из шаблона выше: он появится здесь и будет "
          + "ждать включения тумблером."
        textFormat: Text.PlainText
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        wrapMode: Text.WordWrap
      }
    }

    Repeater {
      model: root.profiles

      delegate: ProfileCard {
        required property var modelData
        required property int index
        width: column.width
        profile: modelData
        preview: root.preview
        busy: root.actionLocked
        foreground: root.fg
        accent: root.accent
        urgent: root.urgent
        warning: root.warning
        muted: root.muted
        onChanged: function(id, enabled) { root.onToggled(id, enabled) }
        onEditRequested: function(id) { root.startEdit(id) }
        onDeleteRequested: function(id) { root.requestDelete(id) }
      }
    }
  }
}
