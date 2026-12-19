# AI-paintcalc

Автономный локальный конвейер для анализа строительных PDF-проектов (КМ/ОГЗ/АКЗ), распознавания спецификаций металлопроката (OCR + Qwen2.5-VL) и расчета расхода огнезащитных красок по ГОСТ с экспортом в Excel.

## Запуск
```bash
python pipeline.py
```

## Установка

```bash
pkg install python tesseract tesseract-data-rus poppler
pip install -r requirements.txt
```
