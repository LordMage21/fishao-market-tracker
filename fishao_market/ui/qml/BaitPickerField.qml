import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

RowLayout {
    id: root
    property bool inherited: true
    // The component only assigns arrays produced by keyList(), so Qt copies
    // them element-wise into list<string> without changing the JS flow.
    property list<string> selectedKeys: []
    property list<string> resetKeys: []
    property list<string> defaultKeys: []
    // Qt boundary: QVariantList of {key, label} maps supplied by Market.baitOptions.
    property var options: []
    // Qt boundary: QVariantMap of localized strings (Market.words).
    property var words: ({})
    // Optional labels so the same picker can select baits or locations.
    property string fieldLabel: ""
    property string resetText: ""
    signal changed()
    signal pickerRequested()

    spacing: 4

    function keyList(value) {
        if (value === undefined || value === null)
            return []
        var source = typeof value === "string" ? value.split(",") : value
        var result = []
        for (var i = 0; i < source.length; i++) {
            var key = String(source[i]).trim()
            if (key.length > 0 && result.indexOf(key) < 0)
                result.push(key)
        }
        return result
    }

    function sameKeys(a, b) {
        var left = keyList(a)
        var right = keyList(b)
        if (left.length !== right.length)
            return false
        for (var i = 0; i < left.length; i++) {
            if (right.indexOf(left[i]) < 0)
                return false
        }
        return true
    }

    function labelFor(key) {
        if (options) {
            for (var i = 0; i < options.length; i++) {
                if (options[i].key === key)
                    return options[i].label
            }
        }
        var parts = String(key).replace(/_/g, " ").split(" ")
        for (var j = 0; j < parts.length; j++) {
            if (parts[j].length > 0)
                parts[j] = parts[j].charAt(0).toUpperCase() + parts[j].slice(1).toLowerCase()
        }
        return parts.join(" ")
    }

    function labels(keys) {
        var list = keyList(keys)
        if (list.length === 0)
            return words.exception_none || "žádné"
        var parts = []
        for (var i = 0; i < list.length; i++)
            parts.push(labelFor(list[i]))
        return parts.join(", ")
    }

    readonly property string previewText: labels(selectedKeys)
    readonly property bool canReset: !sameKeys(selectedKeys, defaultKeys)
    readonly property string resetLabel: root.resetText
        || words.exception_baits_reset || "Výchozí návnady"

    function setState(inherit, value, resetValue, defaultValue) {
        inherited = inherit
        selectedKeys = keyList(value)
        resetKeys = keyList(resetValue)
        defaultKeys = keyList(defaultValue)
    }

    function setSelection(value) {
        selectedKeys = keyList(value)
        inherited = sameKeys(selectedKeys, resetKeys)
        changed()
    }

    function reset() {
        selectedKeys = keyList(defaultKeys)
        inherited = sameKeys(selectedKeys, resetKeys)
        changed()
    }

    function keys() {
        return keyList(selectedKeys)
    }

    function openPicker() {
        pickerRequested()
    }

    Button {
        id: previewButton
        objectName: root.objectName.length ? root.objectName + "Preview" : ""
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Layout.preferredWidth: 0
        implicitHeight: 36
        padding: 0
        hoverEnabled: true
        focusPolicy: Qt.StrongFocus
        onClicked: root.openPicker()
        Accessible.name: (root.fieldLabel || root.words.exception_baits || "Návnady")
                         + ": " + root.previewText
        contentItem: RowLayout {
            spacing: 0
            Text {
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.leftMargin: 12
                Layout.rightMargin: 8
                text: root.previewText
                color: root.inherited ? Theme.muted : Theme.ink
                font.pixelSize: 14
                elide: Text.ElideRight
                verticalAlignment: Text.AlignVCenter
            }
            Rectangle {
                objectName: root.objectName.length ? root.objectName + "Strip" : ""
                Layout.preferredWidth: 34
                Layout.fillHeight: true
                topRightRadius: 6
                bottomRightRadius: 6
                color: previewButton.hovered || previewButton.activeFocus
                       ? Theme.buttonHover : Theme.surface
                Rectangle {
                    anchors.left: parent.left
                    anchors.top: parent.top
                    anchors.bottom: parent.bottom
                    width: 1
                    color: Theme.line
                }
                Column {
                    anchors.centerIn: parent
                    spacing: 3
                    Rectangle {
                        width: 13; height: 2; radius: 1
                        color: previewButton.hovered || previewButton.activeFocus
                               ? Theme.accent : Theme.muted
                    }
                    Rectangle {
                        width: 13; height: 2; radius: 1
                        color: previewButton.hovered || previewButton.activeFocus
                               ? Theme.accent : Theme.muted
                    }
                    Rectangle {
                        width: 13; height: 2; radius: 1
                        color: previewButton.hovered || previewButton.activeFocus
                               ? Theme.accent : Theme.muted
                    }
                }
            }
        }
        background: Rectangle {
            color: Theme.inputBg
            radius: 7
            border.color: previewButton.activeFocus ? Theme.accent
                          : previewButton.hovered ? Theme.accent : Theme.inputBorder
            border.width: previewButton.activeFocus ? 2 : 1
        }
    }

    ToolButton {
        id: resetButton
        objectName: root.objectName.length ? root.objectName + "Reset" : ""
        implicitWidth: 32
        implicitHeight: 32
        text: "\u21BA"
        font.pixelSize: 16
        enabled: root.canReset
        ToolTip.visible: hovered
        ToolTip.text: root.resetLabel
        onClicked: root.reset()
        background: Rectangle {
            radius: width / 2
            color: !resetButton.enabled ? "transparent"
                 : resetButton.hovered ? Theme.mint : Theme.paper
            border.color: resetButton.enabled ? Theme.accent : Theme.line
            border.width: 1
        }
    }
}
