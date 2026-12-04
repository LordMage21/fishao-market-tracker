import QtQuick

Row {
    id: stars
    property int rating: 0
    property int maximum: 5
    property int starSize: 22
    property bool linked: true
    signal chosen(int rating)
    spacing: 2

    Repeater {
        model: stars.maximum
        Item {
            width: stars.starSize + 8
            height: stars.starSize + 8
            Text {
                anchors.centerIn: parent
                text: "\u2605"
                font.pixelSize: stars.starSize
                color: stars.linked
                       ? (index < stars.rating ? Theme.gold : Theme.line)
                       : (index < stars.rating ? Theme.blue : Qt.lighter(Theme.blue, 1.7))
            }
            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: stars.chosen(index + 1)
            }
        }
    }
}
