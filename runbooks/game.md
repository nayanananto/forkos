# Godot TPS

## FPS and graphics
Search for a configuration that still meets the FPS floor. Each frame renders at scale percent of both window dimensions. Lowering scale from 100 to 75 reduces the number of 3D pixels to about 56 percent. Disabling MSAA reduces sample work. Disabling shadows saves light passes and draw calls. Keep the game window visible.

## CPU budget and RAM
CPU is a percentage of the machine's total logical processor capacity. An FPS cap slightly above the target can reduce CPU load when spare frames are rendered. Reducing MSAA and render scale may shrink graphics buffers. Textures and scene assets remain loaded, so the working set can stay above a tight RAM target. Recheck actual usage.

## Verification
Keep the same level and game process. Allow time after each change, then verify two new windows. Revert a failed proposal before the next trial. Gameplay and scene complexity can change over time.
