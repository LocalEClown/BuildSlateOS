import QtQuick

Item {
    id: root
    visible: shell.migrationPromptVisible
    anchors.fill: parent
    z: 90

    property int selectedButton: 0 // 0 = Import v0.5.x Profile, 1 = Start Fresh

    focus: visible

    Keys.onLeftPressed: if (!shell.migrationBusy) selectedButton = 0
    Keys.onRightPressed: if (!shell.migrationBusy) selectedButton = 1
    Keys.onReturnPressed: _activate()
    Keys.onEnterPressed: _activate()
    Keys.onSpacePressed: _activate()

    function _activate() {
        if (shell.migrationBusy)
            return
        if (selectedButton === 0) {
            shell.runImportFromV05()
        } else {
            shell.chooseStartFresh()
        }
    }

    Connections {
        target: shell
        function onPadAction(action) {
            if (!root.visible || shell.migrationBusy)
                return
            if (action === "left") {
                root.selectedButton = 0
            } else if (action === "right") {
                root.selectedButton = 1
            } else if (action === "a") {
                root._activate()
            } else if (action === "b") {
                root.selectedButton = 1
            }
        }
    }

    // Scrim backdrop (no expensive full-screen blur shader)
    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.03, 0.04, 0.07, 0.86)
        MouseArea { anchors.fill: parent } // Swallow clicks behind modal
    }

    Rectangle {
        id: card
        anchors.centerIn: parent
        width: Math.min(parent.width - 64, 680)
        height: contentCol.implicitHeight + 56
        radius: 20
        color: shell.surfaceColor
        border.width: 1
        border.color: shell.glassBorderColor

        Column {
            id: contentCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: 28
            spacing: 16

            Column {
                width: parent.width
                spacing: 6

                Text {
                    text: "WELCOME TO BUILDSLATEOS"
                    color: shell.accentColor
                    font.pixelSize: 11
                    font.weight: Font.Bold
                    font.letterSpacing: 1.4
                }

                Text {
                    width: parent.width
                    text: "Existing v0.5.x Couch Launcher Profile Found"
                    color: shell.fgColor
                    font.pixelSize: 24
                    font.weight: Font.Bold
                    wrapMode: Text.WordWrap
                }

                Text {
                    width: parent.width
                    text: "Import your settings, favorites, custom artwork, fonts, sounds, and cloud-app browser logins into BuildSlateOS, or start with a clean profile."
                    color: shell.fg2Color
                    font.pixelSize: 13
                    wrapMode: Text.WordWrap
                }
            }

            // Read-only safety guarantee box
            Rectangle {
                width: parent.width
                height: safetyText.implicitHeight + 20
                radius: 12
                color: shell.glassColor
                border.width: 1
                border.color: shell.glassBorderColor

                Text {
                    id: safetyText
                    anchors.fill: parent
                    anchors.margins: 10
                    text: "Read-Only Copy Guarantee: Your v0.5.8 folder (" + shell.migrationSourceDir + ") will NEVER be modified or deleted. Both launchers keep working side-by-side."
                    color: shell.fgColor
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
            }

            // Inventory of items discovered for import
            Column {
                width: parent.width
                spacing: 6

                Row {
                    width: parent.width
                    spacing: 8
                    Text {
                        text: "Detected Profile Data"
                        color: shell.fgColor
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                    }
                    Text {
                        text: "· " + shell.migrationTotalSizeLabel + " total"
                        color: shell.fg2Color
                        font.pixelSize: 13
                    }
                }

                Repeater {
                    model: shell.migrationSummaryLines
                    delegate: Row {
                        required property string modelData
                        width: contentCol.width
                        spacing: 8

                        Rectangle {
                            width: 6
                            height: 6
                            radius: 3
                            color: shell.accentColor
                            anchors.verticalCenter: parent.verticalCenter
                        }

                        Text {
                            width: parent.width - 16
                            text: modelData
                            color: shell.fg2Color
                            font.pixelSize: 12
                            elide: Text.ElideRight
                        }
                    }
                }
            }

            Text {
                visible: shell.migrationStatusText.length > 0
                width: parent.width
                text: shell.migrationStatusText
                color: shell.accentColor
                font.pixelSize: 12
                font.weight: Font.Medium
                wrapMode: Text.WordWrap
            }

            // Action buttons
            Row {
                spacing: 12
                width: parent.width

                Rectangle {
                    id: importBtn
                    width: (parent.width - 12) * 0.58
                    height: 46
                    radius: 12
                    opacity: shell.migrationBusy ? 0.6 : 1.0
                    color: shell.accentColor
                    border.width: root.selectedButton === 0 ? 2 : 0
                    border.color: shell.fgColor

                    Text {
                        anchors.centerIn: parent
                        text: shell.migrationBusy ? "Copying Profile…" : "Import v0.5.x Profile"
                        color: "#090c12"
                        font.pixelSize: 14
                        font.weight: Font.Bold
                    }

                    MouseArea {
                        anchors.fill: parent
                        enabled: !shell.migrationBusy
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onEntered: root.selectedButton = 0
                        onClicked: shell.runImportFromV05()
                    }
                }

                Rectangle {
                    id: freshBtn
                    width: (parent.width - 12) * 0.42
                    height: 46
                    radius: 12
                    opacity: shell.migrationBusy ? 0.6 : 1.0
                    color: shell.glassColor
                    border.width: root.selectedButton === 1 ? 2 : 1
                    border.color: root.selectedButton === 1 ? shell.accentColor : shell.glassBorderColor

                    Text {
                        anchors.centerIn: parent
                        text: "Start Fresh"
                        color: shell.fgColor
                        font.pixelSize: 14
                        font.weight: Font.DemiBold
                    }

                    MouseArea {
                        anchors.fill: parent
                        enabled: !shell.migrationBusy
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onEntered: root.selectedButton = 1
                        onClicked: shell.chooseStartFresh()
                    }
                }
            }
        }
    }
}
