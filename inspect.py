src=open("index.html",encoding="utf-8").read()
import re
i=src.find("function render")
print(src[i:i+1500])
