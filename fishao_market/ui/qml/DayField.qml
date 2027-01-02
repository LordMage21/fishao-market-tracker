pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// One ISO day with a calendar popup.  An empty value means "no bound": the
// statistics dialog reads it as the whole history, the export dialog as an
// open range.  Object names are configurable because several instances live
// in the same window and the headless tests find them by name.
Item {
    id: root
    implicitWidth: 180
    implicitHeight: 36
    // ISO day (YYYY-MM-DD) or an empty string for no bound.
    property string value: ""
    // Qt boundary: QVariantMap of localized strings (Market.words).
    property var words: ({})
    property string buttonObjectName: "dayFieldButton"
    property string dialogObjectName: "dayFieldDialog"
    property string defaultButtonObjectName: "dayDefaultButton"
    // ISO day offered as the statistics default; empty hides the button and marking.
    property string defaultDay: ""
    // True turns the inline clear button into a reset-to-default action.
    property bool clearResetsToDefault: false
    // False hides the clear button and the calendar's "no bound" button:
    // a manual price always needs a concrete day, unlike a stats/export bound.
    property bool allowClear: true
    // True makes Sundays unselectable (the market is closed then).
    property bool forbidSundays: false
    // Label used in Accessible.name; falls back to the statistics wording.
    property string fieldLabel: ""
    property string placeholder: words.stats_all_days || "Všechny dny"
    // True renders a selected value in muted ink (e.g. an inherited exception date).
    property bool mutedValue: false
    signal picked(string day)
    signal cleared()

    readonly property string displayText: value.length > 0
        ? formatDay(value)
        : placeholder
    property int shownYear: new Date().getFullYear()
    property int shownMonth: new Date().getMonth()

    function dateValue(day) {
        var parts = String(day).split("-")
        if (parts.length !== 3)
            return new Date()
        return new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]))
    }

    function formatDay(day) {
        return Qt.formatDate(dateValue(day), "dd-MM-yyyy")
    }

    function openPicker() {
        var selected = value.length > 0 ? dateValue(value)
            : (defaultDay.length > 0 ? dateValue(defaultDay) : new Date())
        shownYear = selected.getFullYear()
        shownMonth = selected.getMonth()
        calendarDialog.open()
    }

    function closePicker() {
        if (calendarDialog.visible)
            calendarDialog.close()
    }

    function shiftMonth(delta) {
        var next = new Date(shownYear, shownMonth + delta, 1)
        shownYear = next.getFullYear()
        shownMonth = next.getMonth()
    }

    function chooseDate(day) {
        var today = new Date()
        today.setHours(23, 59, 59, 999)
        if (day > today)
            return
        if (root.forbidSundays && day.getDay() === 0)
            return
        root.picked(Qt.formatDate(day, "yyyy-MM-dd"))
        calendarDialog.close()
    }

    RowLayout {
        anchors.fill: parent
        spacing: 4

        Button {
            id: dateButton
            objectName: root.buttonObjectName
            Layout.fillWidth: true
            implicitHeight: 36
            padding: 0
            hoverEnabled: true
            focusPolicy: Qt.StrongFocus
            onClicked: root.openPicker()
            Accessible.name: (root.fieldLabel || root.words.stats_from || "Počítat od") + ": " + root.displayText
            contentItem: RowLayout {
                spacing: 6
                Text {
                    Layout.fillWidth: true
                    Layout.leftMargin: 12
                    Layout.rightMargin: 4
                    text: root.displayText
                    color: root.value.length > 0
                           ? (root.mutedValue ? Theme.muted : Theme.ink)
                           : Theme.muted
                    font.pixelSize: 14
                    elide: Text.ElideRight
                    verticalAlignment: Text.AlignVCenter
                }
                Item {
                    Layout.preferredWidth: 28
                    Layout.fillHeight: true
                    Rectangle {
                        anchors.centerIn: parent
                        width: 15
                        height: 14
                        radius: 2
                        color: "transparent"
                        border.color: dateButton.hovered ? Theme.accent : Theme.muted
                        border.width: 1
                        Rectangle {
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            height: 4
                            radius: 1
                            color: dateButton.hovered ? Theme.accent : Theme.muted
                        }
                        Rectangle {
                            x: 3; y: -1; width: 2; height: 3; radius: 1
                            color: dateButton.hovered ? Theme.accent : Theme.muted
                        }
                        Rectangle {
                            x: 10; y: -1; width: 2; height: 3; radius: 1
                            color: dateButton.hovered ? Theme.accent : Theme.muted
                        }
                    }
                }
            }
            background: Rectangle {
                color: Theme.inputBg
                radius: 7
                border.color: dateButton.activeFocus ? Theme.accent
                              : dateButton.hovered ? Theme.accent : Theme.inputBorder
                border.width: dateButton.activeFocus ? 2 : 1
            }
        }

        ToolButton {
            id: clearButton
            objectName: root.objectName.length ? root.objectName + "ClearButton" : "dayFieldClearButton"
            visible: root.allowClear && (root.clearResetsToDefault && root.defaultDay.length > 0
                     ? root.value !== root.defaultDay : root.value.length > 0)
            implicitWidth: 32
            implicitHeight: 32
            text: (root.clearResetsToDefault && root.defaultDay.length > 0) ? "\u21BA" : "\u00d7"
            font.pixelSize: 16
            ToolTip.visible: hovered
            ToolTip.text: (root.clearResetsToDefault && root.defaultDay.length > 0)
                          ? (root.words.stats_reset_default || "Výchozí den ({day})").replace("{day}", root.formatDay(root.defaultDay))
                          : root.placeholder
            Accessible.name: ToolTip.text
            onClicked: {
                if (root.clearResetsToDefault && root.defaultDay.length > 0)
                    root.picked(root.defaultDay)
                else
                    root.cleared()
            }
            background: Rectangle {
                radius: width / 2
                color: clearButton.hovered ? Theme.mint : Theme.paper
                border.color: Theme.accent
                border.width: 1
            }
        }
    }

    Dialog {
        id: calendarDialog
        objectName: root.dialogObjectName
        title: root.words.stats_pick_day || "Vybrat datum"
        modal: true
        width: 360
        height: 430
        anchors.centerIn: Overlay.overlay
        padding: 12
        background: Rectangle {
            color: Theme.paper
            border.color: Theme.line
            radius: 10
        }
        ColumnLayout {
            anchors.fill: parent
            spacing: 8
            RowLayout {
                Layout.fillWidth: true
                ToolButton {
                    text: "\u2039"
                    font.pixelSize: 20
                    onClicked: root.shiftMonth(-1)
                }
                Label {
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignHCenter
                    text: Qt.formatDate(new Date(root.shownYear, root.shownMonth, 1), "MMMM yyyy")
                    color: Theme.ink
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                }
                ToolButton {
                    text: "\u203a"
                    font.pixelSize: 20
                    onClicked: root.shiftMonth(1)
                }
            }
            DayOfWeekRow {
                Layout.fillWidth: true
            }
            MonthGrid {
                id: monthGrid
                Layout.fillWidth: true
                Layout.fillHeight: true
                month: root.shownMonth
                year: root.shownYear
                onClicked: date => {
                    if (date.getFullYear() === monthGrid.year
                            && date.getMonth() === monthGrid.month)
                        root.chooseDate(date)
                }
                delegate: Item {
                    id: dayCell
                    // MonthGrid supplies day/month/year/today; selection is our own value.
                    required property int day
                    required property int month
                    required property int year
                    required property bool today
                    readonly property bool isSelected: root.value.length > 0
                        && day === root.dateValue(root.value).getDate()
                        && month === root.dateValue(root.value).getMonth()
                        && year === root.dateValue(root.value).getFullYear()
                    readonly property bool isDefault: root.defaultDay.length > 0
                        && day === root.dateValue(root.defaultDay).getDate()
                        && month === root.dateValue(root.defaultDay).getMonth()
                        && year === root.dateValue(root.defaultDay).getFullYear()
                    readonly property bool inMonth: month === root.shownMonth
                    readonly property bool isSunday: new Date(year, month, day).getDay() === 0
                    Rectangle {
                        anchors.centerIn: parent
                        width: 32; height: 32; radius: 16
                        color: dayCell.isSelected ? Theme.accent
                               : dayCell.isDefault ? Theme.mint : "transparent"
                        border.color: dayCell.isDefault && !dayCell.isSelected
                                      ? Theme.accent : "transparent"
                        border.width: 1
                    }
                    Text {
                        anchors.centerIn: parent
                        text: dayCell.day
                        color: dayCell.isSelected ? Theme.paper
                               : dayCell.isDefault ? Theme.teal
                               : dayCell.inMonth && !(root.forbidSundays && dayCell.isSunday) ? Theme.ink : Theme.muted
                        font.pixelSize: 13
                        font.weight: (dayCell.isSelected || dayCell.isDefault)
                                     ? Font.DemiBold : Font.Normal
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                ActionButton {
                    visible: root.allowClear
                    text: root.placeholder
                    onClicked: {
                        root.cleared()
                        calendarDialog.close()
                    }
                }
                ActionButton {
                    objectName: root.defaultButtonObjectName
                    visible: root.defaultDay.length > 0
                    text: root.words.stats_default_day || "Výchozí den"
                    onClicked: {
                        root.picked(root.defaultDay)
                        calendarDialog.close()
                    }
                }
                Item { Layout.fillWidth: true }
                ActionButton {
                    text: root.words.custom_close || "Zavřít"
                    onClicked: calendarDialog.close()
                }
            }
        }
    }
}
