---
title: Camera and lens
level: intermediate
summary: Choose the lens, sensor, height, focus and blur for a shot, then frame it like a photographer.
nodes: Lop/camera, Object/cam, Lop/karmarendersettings
---
## Name the shot, pick the lens
Goal: a camera built for one named shot, with a lens that suits it.
Concepts: Lop/camera, shot type, focal length, wide versus long, perspective, real scale
Done when: a camera prim's focalLength is not the default but fits the named shot (85 to 135 mm full frame for a portrait, 24 to 35 mm for an environment).

## Sensor and aspect
Goal: lens and frame shape agree with the chosen sensor.
Concepts: horizontalAperture, Super 35, full frame, crop factor, aspectratio, Lop/karmarendersettings
Done when: horizontalAperture is 24.89 or 36 mm, the focal length is converted for that sensor, and the render resolution ratio matches the camera aspect within 1 percent.

## Place and aim
Goal: a camera at a height that suits the subject's scale, aimed at it.
Concepts: translate, look at primitive, camera height, eye level, low angle, scale cues
Done when: the camera looks at the subject prim, its height is 1 to 1.6 m for a human scale or huge subject, and the subject is inside the view.

## Focus and f-stop
Goal: sharp focus on the subject, deep for big things, shallow for small.
Concepts: focusDistance, fStop, depth of field, Enable Depth of Field, bounding box centre
Done when: focusDistance is within 5 percent of the measured camera to subject distance, fStop is 8 or higher for a large subject or 5.6 or lower for a small one, and depth of field is on in the render settings.

## Motion blur
Goal: natural blur from a 180 degree shutter.
Concepts: shutter open, shutter close, 180 degree shutter, Enable Motion Blur, velocity blur
Done when: shutter open is -0.25 and close is 0.25 (or Shutter Time is 0.5 on a cam), and motion blur is on in the render settings.

## Frame it
Goal: a foreground element and the subject on a third line.
Concepts: rule of thirds, foreground element, leading lines, headroom, horizon
Done when: a foreground object lies between the camera and subject, closer to the lens than half the subject distance, and the subject centre projects to about 0.33 or 0.67 of the frame width.

## Three ways
Goal: one subject framed for three shot types.
Concepts: shot list, lens by shot, height, f-stop, focus distance, camera naming
Done when: three cameras target the same subject with focal lengths differing by at least a factor of two, each with its own measured focusDistance and a suitable fStop.

Exercise: Frame one subject three ways: wide establishing, medium and close-up. Name each camera by its shot and set every value on purpose.
