"""Make an orthographic study view with numbered parts. Offscreen VTK, no ANSA."""
import argparse
import math
from pathlib import Path

import vtk
from inspect_cad import read

COLORS = ("2475BA", "009687", "D69F27", "CC5337", "8457B7", "0085A3", "AC497A", "71883A")


def rgb(code):
    return tuple(v / 255 for v in bytes.fromhex(code))


def render(args):
    parts = read(args.model).Solids()
    if not parts or not all(p.isValid() for p in parts):
        raise ValueError("先检查输入实体")
    shifts = {}
    for number, x, y, z in args.shift:
        if int(number) != number or not 1 <= number <= len(parts) or number in shifts:
            raise ValueError("位移编号应唯一且属于本次回读")
        shifts[int(number)] = (x, y, z)
    if not all(math.isfinite(v) for v in args.view) or not any(args.view):
        raise ValueError("观察方向必须非零且有限")
    if args.output.exists() or args.output.suffix.lower() != ".png":
        raise ValueError("使用新的 PNG 路径")
    scene = vtk.vtkRenderer()
    scene.SetBackground(1, 1, 1)
    win = vtk.vtkRenderWindow()
    win.SetOffScreenRendering(1)
    win.SetSize(1800, 1100)
    win.AddRenderer(scene)
    for i, part in enumerate(parts, 1):
        code = COLORS[(i-1) % len(COLORS)]
        part = part.translate(shifts.get(i, (0, 0, 0)))
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(part.toVtkPolyData(0.04, 0.08))
        mapper.ScalarVisibilityOff()
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        actor.GetProperty().SetColor(*rgb(code))
        actor.GetProperty().SetAmbient(0.36)
        actor.GetProperty().SetDiffuse(0.65)
        scene.AddActor(actor)
        label = vtk.vtkTextActor()
        label.SetInput(f"{i:02d}")
        label.SetPosition(20+68*((i-1) % 24), 1040-45*((i-1)//24))
        label.GetTextProperty().SetFontSize(36)
        label.GetTextProperty().SetColor(*rgb(code))
        scene.AddViewProp(label)
        print(i, code, "shift", shifts.get(i, (0, 0, 0)))
    cam = scene.GetActiveCamera()
    cam.SetPosition(*args.view)
    cam.SetViewUp(*(0, 1, 0) if not any(args.view[:2]) else (0, 0, 1))
    cam.ParallelProjectionOn()
    scene.ResetCamera()
    win.Render()
    buf = vtk.vtkWindowToImageFilter()
    buf.SetInput(win)
    buf.Update()
    writer = vtk.vtkPNGWriter()
    writer.SetFileName(str(args.output))
    writer.SetInputConnection(buf.GetOutputPort())
    writer.Write()
    win.Finalize()
    if not args.output.is_file() or not args.output.stat().st_size:
        raise RuntimeError("渲染未产生 PNG")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--view", nargs=3, type=float, default=[1, -4, 2])
    parser.add_argument("--shift", nargs=4, type=float, action="append", default=[],
                        metavar=("ID", "X", "Y", "Z"))
    render(parser.parse_args())
