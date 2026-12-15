import QtQuick
import QtQuick.Controls

Rectangle {
    id: group
    // Qt boundary: QVariantMap of localized strings (Market.words).
    required property var words
    required property int variant
    signal chosen(int variant)
    implicitWidth: Math.ceil(Math.max(first.implicitWidth, second.implicitWidth) * 2 + 8)
    implicitHeight: 36
    radius: 8
    color: Theme.switchTrack
    border.color: Theme.line
    border.width: 1
    component Segment: Button {
        required property int number
        width: (group.width - 8) / 2
        height: group.height - 6
        horizontalPadding: 4
        text: number === 0 ? group.words.regular : group.words.shiny
        checked: group.variant === number
        font.pixelSize: 12
        font.weight: checked ? Font.DemiBold : Font.Normal
        Accessible.role: Accessible.RadioButton
        Accessible.checked: checked
        contentItem: Text {
            text: parent.text
            font: parent.font
            color: parent.checked ? Theme.accent : Theme.muted
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: Rectangle {
            implicitWidth: 66
            radius: 6
            color: parent.checked ? Theme.paper : "transparent"
            border.width: parent.visualFocus ? 2 : (parent.checked ? 1 : 0)
            border.color: parent.visualFocus ? Theme.accent : Theme.line
        }
        onClicked: group.chosen(number)
    }
    Row {
        x: 3; y: 3; spacing: 2
        Segment { id: first; number: 0 }
        Segment { id: second; number: 1 }
    }
}
