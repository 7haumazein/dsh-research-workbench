"""Audited SVG/PNG bar plot, copied into each chart; requires only Pillow.

Run `python code/plot.py` in the chart folder. CSV is generated from data point IDs.
"""
import csv
import json
import os
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw, ImageFont


def plot(folder):
    spec = json.loads((folder / "chart-spec.json").read_text(encoding="utf-8"))
    with (folder / "data.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    values = [float(r["value"]) for r in rows]
    width, height = max(900,len(rows)*105+180), 600
    left, right, top, bottom = 110, width-40, 100, 445
    lows, highs = [float(r["lower"]) for r in rows], [float(r["upper"]) for r in rows]
    lo, hi = min(0,min(lows)), max(0,max(highs))
    span = (hi-lo) or 1
    hi += span*.17
    if lo < 0:
        lo -= span*.1
    def y(value):
        return bottom-(value-lo)/(hi-lo)*(bottom-top)
    image = Image.new("RGB",(width,height),"white")
    draw = ImageDraw.Draw(image)
    font_path = next((p for p in [Path(os.environ.get('WINDIR',os.environ.get('SystemRoot','')))/'Fonts/msyh.ttc',Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')] if p.is_file()),None)
    font = ImageFont.truetype(str(font_path),17) if font_path else ImageFont.load_default()
    title_font = ImageFont.truetype(str(font_path),23) if font_path else font
    ET.register_namespace("","http://www.w3.org/2000/svg")
    svg = ET.Element("{http://www.w3.org/2000/svg}svg",{"width":str(width),"height":str(height),"viewBox":f"0 0 {width} {height}"})
    def node(tag,attrs):
        return ET.SubElement(svg,"{http://www.w3.org/2000/svg}"+tag,{k:str(v) for k,v in attrs.items()})
    node("rect",{"width":width,"height":height,"fill":"white"})
    def line(x0,y0,x1,y1,color="#ccd2d9",stroke=1):
        draw.line((x0,y0,x1,y1),fill=color,width=stroke)
        node("line",{"x1":x0,"y1":y0,"x2":x1,"y2":y1,"stroke":color,"stroke-width":stroke})
    def text(x,y0,value,size=17,color="#202d3a"):
        draw.text((x,y0),value,fill=color,font=title_font if size==23 else font)
        element=node("text",{"x":x,"y":y0+size,"fill":color,"font-size":size,"font-family":"Microsoft YaHei, sans-serif"})
        element.text=value
    def rectangle(x0,y0,x1,y1,color):
        draw.rectangle((x0,y0,x1,y1),fill=color)
        node("rect",{"x":x0,"y":y0,"width":x1-x0,"height":max(1,y1-y0),"fill":color})
    text(left,20,spec["question"],23)
    text(left,57,rows[0]["unit"]+" · "+rows[0]["content_type"])
    for i in range(6):
        value=lo+(hi-lo)*i/5
        line(left,y(value),right,y(value))
        text(10,y(value)-9,f"{value:.3g}")
    line(left,y(0),right,y(0),"#202d3a",2)
    slot=(right-left)/len(rows)
    for i,(v,row) in enumerate(zip(values,rows)):
        x=left+slot*(i+.5)
        approx=row["value_quality"]=="approximate_from_image"
        color="#e6a343" if approx else "#247d98"
        rectangle(x-slot*.29,min(y(v),y(0)),x+slot*.29,max(y(v),y(0)),color)
        if approx:
            line(x,y(lows[i]),x,y(highs[i]),"#444444",2)
            line(x-5,y(lows[i]),x+5,y(lows[i]),"#444444",2)
            line(x-5,y(highs[i]),x+5,y(highs[i]),"#444444",2)
        label=("约 " if approx else "")+(f"{v:.{int(row['display_decimals'])}f}" if approx else str(v))
        text(x-slot*.28,min(y(v),y(highs[i]))-30,label)
        text(x-slot*.28,bottom+20,row["period"])
    rectangle(left,535,left+18,553,"#247d98"); text(left+28,532,"原始来源核验值")
    rectangle(left+240,535,left+258,553,"#e6a343"); text(left+268,532,"原图估读（区间）")
    ET.ElementTree(svg).write(folder / "chart.svg",encoding="utf-8",xml_declaration=True)
    image.save(folder / "chart.png")


if __name__ == "__main__":
    plot(Path(__file__).resolve().parents[1])
