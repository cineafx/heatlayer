# T3S Bonn Accessory mount CAD

`t3s-bonn-accessory.step` is the CAD source for the T3S accessory sleeve mounted on the Bonn
accessory base for the Steam Frame. It is a remix of Steffan "Ruu" Donal's
[Bonn Mounts](https://www.printables.com/model/1902859),
reusing the Bonn accessory dovetail 1:1 from that template base. The T3S accessory sleeve and
associated changes were added on 2027-01-02.

The mount design (including the reused dovetail) is distributed under **GPL-3.0**
(see `LICENSE-GPL-3.0.txt`), as the original Bonn Mounts licence requires.

This CAD design is separate from heatlayer's MIT-licensed software; the software does not use or
include it at runtime. Export an STL/3MF from the STEP in your CAD tool or slicer for printing.

## Printing starting point

These are only a basic starting point, not a tuned profile:

- PETG
- 0.2 mm layer height
- 3 perimeters
- 5 top/bottom layers (so the thin hull is solid and gets no infill)
- 15% infill, e.g. cubic (percentage and pattern is not critical)
- organic/tree supports for the dovetail

The T3S is held by a snug interference fit; depending on printer calibration and
filament, you may need to make small adjustments to the STEP dimensions/tolerances for your own
setup. To remove the camera push it out using the circular hole.
