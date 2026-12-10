src = open("index.html", encoding="utf-8").read()
# locate my old tail block (starts with showPage function comment)
i = src.find("/* ======================================================================== ")
j = src.rfind("<script>")
print("tail marker at", i, "last <script> at", j)
# what does the region from i-200 to i look like?
print(repr(src[max(0,i-150):i]))
