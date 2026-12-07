import QtQuick

Item {
    id: root
    property bool open: false
    property int focusedBtn: 0 // 0 = Play (default), 1 = Favorite, 2 = Pin to Dock, 3 = Close
    signal closeRequested()

    visible: open
    anchors.fill: parent
    z: 80
    focus: visible

    onOpenChanged: {
        if (open) {
            focusedBtn = 0
        }
    }

    function _activateButton(idx) {
        if (idx === 0) {
            shell.launchCurrentItem()
            root.closeRequested()
        } else if (idx === 1) {
            shell.toggleFavoriteCurrent()
        } else if (idx === 2) {
            shell.toggleDockPinCurrent()
        } else {
            root.closeRequested()
        }
    }

    Connections {
        target: shell
        function onPadAction(action) {
            if (!root.open)
                return
            if (action === "left") {
                root.focusedBtn = (root.focusedBtn + 3) % 4
            } else if (action === "right") {
                root.focusedBtn = (root.focusedBtn + 1) % 4
            } else if (action === "a") {
                root._activateButton(root.focusedBtn)
            } else if (action === "x") {
                shell.toggleDockPinCurrent()
            } else if (action === "b") {
                root.closeRequested()
            }
        }
    }

    Keys.onEscapePressed: root.closeRequested()
    Keys.onPressed: function(event) {
        if (event.key === Qt.Key_Left) {
            root.focusedBtn = (root.focusedBtn + 3) % 4
            event.accepted = true
        } else if (event.key === Qt.Key_Right) {
            root.focusedBtn = (root.focusedBtn + 1) % 4
            event.accepted = true
        } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter || event.key === Qt.Key_Space) {
            root._activateButton(root.focusedBtn)
            event.accepted = true
        } else if (event.key === Qt.Key_X) {
            shell.toggleDockPinCurrent()
            event.accepted = true
        } else if (event.key === Qt.Key_F) {
            shell.toggleFavoriteCurrent()
            event.accepted = true
        } else if (event.key === Qt.Key_Backspace) {
            root.closeRequested()
            event.accepted = true
        }
    }

    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.03, 0.04, 0.07, 0.80)
        MouseArea {
            anchors.fill: parent
            onClicked: root.closeRequested()
        }
    }

    Rectangle {
        anchors.centerIn: parent
        width: Math.min(parent.width - 80, 740)
        height: detailCol.implicitHeight + 36
        radius: 20
        color: shell.surfaceColor
        border.width: 1
        border.color: shell.glassBorderColor
        clip: true

        MouseArea { anchors.fill: parent }

        Column {
            id: detailCol
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            spacing: 16

            // Hero Artwork Header Banner (Phase 5 expands full details sheet)
            Item {
                width: parent.width
                height: 230
                clip: true

                Rectangle {
                    anchors.fill: parent
                    gradient: Gradient {
                        GradientStop { position: 0.0; color: shell.focusedColor }
                        GradientStop { position: 1.0; color: shell.surfaceColor }
                    }
                }

                Image {
                    id: heroImg
                    anchors.fill: parent
                    source: shell.focusedHeroUrl.length > 0 ? shell.focusedHeroUrl : shell.focusedGridUrl
                    fillMode: Image.PreserveAspectCrop
                    asynchronous: true
                    smooth: true
                }

                Rectangle {
                    anchors.fill: parent
                    gradient: Gradient {
                        GradientStop { position: 0.0; color: Qt.rgba(0.05, 0.07, 0.11, 0.15) }
                        GradientStop { position: 1.0; color: shell.surfaceColor }
                    }
                }

                // Cover thumbnail inset if hero logo is missing
                Image {
                    visible: shell.focusedLogoUrl.length > 0 && status === Image.Ready
                    anchors.left: parent.left
                    anchors.bottom: parent.bottom
                    anchors.leftMargin: 28
                    anchors.bottomMargin: 12
                    width: 280
                    height: 78
                    source: shell.focusedLogoUrl
                    fillMode: Image.PreserveAspectFit
                    horizontalAlignment: Image.AlignLeft
                    asynchronous: true
                }
            }

            Column {
                width: parent.width - 56
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 12

                Text {
                    width: parent.width
                    text: shell.focusedTitle
                    color: shell.fgColor
                    font.pixelSize: 28
                    font.weight: Font.Bold
                    wrapMode: Text.WordWrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                }

                Text {
                    width: parent.width
                    text: {
                        var parts = []
                        if (shell.focusedSource.length > 0) parts.push(shell.focusedSource)
                        if (shell.focusedPlaytime.length > 0) parts.push(shell.focusedPlaytime)
                        if (shell.focusedType.length > 0) parts.push(shell.focusedType === "app" ? "App" : "Game")
                        if (shell.focusedFavorite) parts.push("\u2605 Favorite")
                        if (shell.focusedDockPinned) parts.push("Pinned to Dock")
                        return parts.join("  \u00b7  ")
                    }
                    color: shell.fg2Color
                    font.pixelSize: 13
                    font.weight: Font.Medium
                }

                Row {
                    width: parent.width
                    spacing: 10

                    // Button 0: Play / Launch (first & default)
                    Rectangle {
                        width: launchText.implicitWidth + 30
                        height: 42
                        radius: 10
                        color: shell.accentColor
                        border.width: root.focusedBtn === 0 ? 2 : 0
                        border.color: "#ffffff"

                        Text {
                            id: launchText
                            anchors.centerIn: parent
                            text: shell.focusedType === "app" ? "Launch (A)" : "Play (A)"
                            color: "#090c12"
                            font.pixelSize: 13
                            font.weight: Font.Bold
                        }

                        MouseArea {
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onEntered: root.focusedBtn = 0
                            onClicked: root._activateButton(0)
                        }
                    }

                    // Button 1: Favorite
                    Rectangle {
                        width: favText.implicitWidth + 24
                        height: 42
                        radius: 10
                        color: shell.glassColor
                        border.width: root.focusedBtn === 1 ? 2 : 1
                        border.color: root.focusedBtn === 1 ? "#ffffff" : shell.glassBorderColor

                        Text {
                            id: favText
                            anchors.centerIn: parent
                            text: shell.focusedFavorite ? "\u2605 Unfavorite" : "\u2606 Favorite"
                            color: shell.fgColor
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                        }

                        MouseArea {
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onEntered: root.focusedBtn = 1
                            onClicked: root._activateButton(1)
                        }
                    }

                    // Button 2: Pin to Dock
                    Rectangle {
                        width: pinText.implicitWidth + 24
                        height: 42
                        radius: 10
                        color: shell.glassColor
                        border.width: root.focusedBtn === 2 ? 2 : 1
                        border.color: root.focusedBtn === 2 ? "#ffffff" : shell.glassBorderColor

                        Text {
                            id: pinText
                            anchors.centerIn: parent
                            text: shell.focusedDockPinned ? "Unpin from Dock (X)" : "Pin to Dock (X)"
                            color: shell.fgColor
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                        }

                        MouseArea {
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onEntered: root.focusedBtn = 2
                            onClicked: root._activateButton(2)
                        }
                    }

                    // Button 3: Close (B)
                    Rectangle {
                        width: closeText.implicitWidth + 22
                        height: 42
                        radius: 10
                        color: shell.glassColor
                        border.width: root.focusedBtn === 3 ? 2 : 1
                        border.color: root.focusedBtn === 3 ? "#ffffff" : shell.glassBorderColor

                        Text {
                            id: closeText
                            anchors.centerIn: parent
                            text: "Close (B)"
                            color: shell.fgColor
                            font.pixelSize: 13
                            font.weight: Font.Medium
                        }

                        MouseArea {
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            onEntered: root.focusedBtn = 3
                            onClicked: root._activateButton(3)
                        }
                    }
                }
            }
        }
    }
}
