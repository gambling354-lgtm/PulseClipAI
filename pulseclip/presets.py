"""Explicit export-only presets; no changes to folders or analysis preferences."""
PRESETS={
    "TikTok • весь экран":{"layout":"fit","resolution":"1080","fps":"60","quality":"balanced","caption_position":"bottom","fade":False},
    "TikTok • динамический обзор":{"layout":"smart_dual","resolution":"1080","fps":"60","quality":"balanced","caption_position":"middle","fade":False},
    "TikTok • два плана":{"layout":"dual","resolution":"1080","fps":"60","quality":"balanced","caption_position":"middle","fade":False},
    "TikTok • крупный план":{"layout":"crop","resolution":"1080","fps":"60","quality":"high","caption_position":"bottom","fade":False},
    "Быстрая проверка • 720p":{"layout":"fit","resolution":"720","fps":"30","quality":"fast","caption_position":"bottom","fade":False},
}
def apply(cfg,name):
    if name not in PRESETS:raise ValueError("Неизвестный профиль")
    return {**cfg,**PRESETS[name]}
