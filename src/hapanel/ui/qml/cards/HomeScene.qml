import QtQuick
import QtQuick3D

// The picture of the home card: every box of `card.homeBoxes` as one built-in cube, seen by an
// orthographic camera that never moves. Home3D.qml loads this file, and only when the window
// draws with OpenGL. Shadows and anti-aliasing are off, each written out although it is the
// default: no light casts a shadow, no box casts or receives one, and the scene has no
// multisampling, no supersampling, no temporal or specular anti-aliasing and no ambient
// occlusion. `smooth` is off as well: the card layer stretches the scene's picture when the
// display scale is not 1, and that takes the nearest pixel instead of blending neighbours.
// Nothing here moves, so the scene is drawn again only when the card changes.
// One scene unit is one pixel of the card: the boxes come in metres (x to the right, z toward
// the viewer, y up, which are the axes of Qt Quick 3D) and one node scales them by
// `card.homeScale` about the plan point (`homeX`, `homeZ`), which lands on the card's centre.
// The camera looks at that point from `homeYaw` degrees to the right of the front and
// `homePitch` degrees up. The light and the sizes here are UNVERIFIED on the real panel.
View3D {
    id: root

    property QtObject card: null
    readonly property real yaw: (card ? card.homeYaw : 0) * Math.PI / 180
    readonly property real pitch: (card ? card.homePitch : 0) * Math.PI / 180
    readonly property real distance: width + height  // farther than any box of the card is deep

    objectName: "homeScene"
    smooth: false
    camera: eye

    environment: SceneEnvironment {
        backgroundMode: SceneEnvironment.Transparent
        antialiasingMode: SceneEnvironment.NoAA
        temporalAAEnabled: false
        specularAAEnabled: false
        aoEnabled: false
    }

    OrthographicCamera {
        id: eye

        x: root.distance * Math.sin(root.yaw) * Math.cos(root.pitch)
        y: root.distance * Math.sin(root.pitch)
        z: root.distance * Math.cos(root.yaw) * Math.cos(root.pitch)
        eulerRotation.x: root.card ? -root.card.homePitch : 0
        eulerRotation.y: root.card ? root.card.homeYaw : 0
        clipNear: 1
        clipFar: 2 * root.distance
    }

    DirectionalLight {
        eulerRotation.x: -50
        eulerRotation.y: 20
        ambientColor: "#808080"
        castsShadow: false
    }

    Node {
        scale.x: root.card ? root.card.homeScale : 0
        scale.y: root.card ? root.card.homeScale : 0
        scale.z: root.card ? root.card.homeScale : 0

        Node {
            x: root.card ? -root.card.homeX : 0
            z: root.card ? -root.card.homeZ : 0

            Repeater3D {
                model: root.card ? root.card.homeBoxes : []

                Model {
                    source: "#Cube"  // 100 units a side
                    x: modelData.x
                    y: modelData.y
                    z: modelData.z
                    scale.x: modelData.sx / 100
                    scale.y: modelData.sy / 100
                    scale.z: modelData.sz / 100
                    castsShadows: false
                    receivesShadows: false
                    materials: PrincipledMaterial {
                        baseColor: modelData.color
                        roughness: 0.85
                        metalness: 0
                    }
                }
            }
        }
    }
}
