"""Realistic SAMPLE data for mock mode: 60+ products in raw Keepa format plus sample supplier price lists.

Brand and product names are real so the screens look right, but every ASIN, UPC, price, cost and sales
figure below is INVENTED. Nothing here is a real offer. Mock mode exists so the whole system can be
exercised end to end before a Keepa key is added.
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import random
from pathlib import Path
from typing import Any

from .. import keepa_decode as K

ROOT_CATEGORIES = {
    "toys": (165793011, "Toys & Games"),
    "kitchen": (1055398, "Home & Kitchen"),
    "beauty": (3760911, "Beauty & Personal Care"),
    "household": (3760901, "Health & Household"),
    "grocery": (16310101, "Grocery & Gourmet Food"),
    "pet": (2619533011, "Pet Supplies"),
}

SUPPLIERS = {
    "northeast_hba": "Northeast HBA Wholesale (SAMPLE)",
    "great_lakes_toys": "Great Lakes Toy Distributors (SAMPLE)",
    "pacific_home": "Pacific Home & Kitchen Supply (SAMPLE)",
    "heartland_grocery_pet": "Heartland Grocery & Pet (SAMPLE)",
}

# cat, brand, amazon title, supplier title (None = derive), L, W, H (in), lb, avg price, pattern,
# Amazon in-stock %, FBA offers, monthly sold, items in listing, hazmat, supplier, case pack, each cost, MOQ
_P = [
    # ---------------- health, beauty, personal care
    ("beauty", "Degree", "Degree Men Antiperspirant Deodorant Stick Cool Rush 2.7 oz", None, 5.6, 2.6, 1.4, 0.24, 7.99, "stable", 0, 9, 2600, 1, False, "northeast_hba", 12, 3.15, 1),
    ("beauty", "Dove", "Dove Beauty Bar Sensitive Skin 3.75 oz, 14 Bars", "DOVE BAR SENSITIVE 3.75OZ 14 BARS", 9.0, 5.5, 3.5, 3.6, 17.49, "stable", 12, 11, 3100, 14, False, "northeast_hba", 6, 9.10, 1),
    ("beauty", "Native", "Native Deodorant Coconut & Vanilla Aluminum Free 2.65 oz", None, 5.5, 2.5, 1.3, 0.25, 12.97, "stable", 8, 7, 1900, 1, False, "northeast_hba", 12, 3.20, 1),
    ("beauty", "CeraVe", "CeraVe Moisturizing Cream for Dry Skin 19 oz", None, 4.6, 4.6, 4.3, 1.35, 17.78, "stable", 95, 6, 9800, 1, False, "northeast_hba", 12, 8.40, 1),
    ("beauty", "Gillette", "Gillette Fusion5 Mens Razor Blade Refills, 8 Count", "GILLETTE FUSION5 CART 8CT", 4.1, 3.7, 1.0, 0.19, 27.47, "stable", 5, 6, 2400, 1, False, "northeast_hba", 6, 11.40, 1),
    ("beauty", "Old Spice", "Old Spice High Endurance Deodorant Pure Sport 3 oz (Pack of 2)", "OLD SPICE HE DEO PURE SPORT 3OZ", 5.8, 5.2, 1.5, 0.52, 13.94, "stable", 10, 8, 1500, 2, False, "northeast_hba", 12, 2.15, 1),
    ("beauty", "Suave", "Suave Kids 3 in 1 Shampoo Conditioner Body Wash Watermelon 28 oz (Pack of 3)", "SUAVE KIDS 3IN1 WATERMELON 28OZ", 9.5, 8.6, 3.2, 5.6, 16.47, "stable", 0, 5, 620, 3, False, "northeast_hba", 6, 2.85, 1),
    ("beauty", "Secret", "Secret Dry Spray Antiperspirant Aerosol Powder Fresh 4.1 oz", None, 6.6, 1.9, 1.9, 0.33, 10.97, "stable", 4, 5, 820, 1, True, "northeast_hba", 12, 3.05, 1),
    ("beauty", "Neutrogena", "Neutrogena Hydro Boost Water Gel Face Moisturizer 1.7 oz", None, 2.9, 2.9, 2.4, 0.3, 19.97, "stable", 14, 22, 7400, 1, False, "northeast_hba", 12, 7.20, 1),
    ("beauty", "Olay", "Olay Regenerist Micro-Sculpting Cream Face Moisturizer 1.7 oz", "REGEN MSC CRM 1.7Z JAR", 3.3, 3.3, 3.2, 0.42, 28.94, "stable", 9, 5, 2100, 1, False, "northeast_hba", 6, 10.75, 1),
    ("beauty", "Burt's Bees", "Burt's Bees Lip Balm Original Beeswax 0.15 oz, 4 Count", "BURTS BEES LIP BALM BEESWAX 4CT BLISTER", 5.9, 3.6, 0.7, 0.11, 9.98, "stable", 20, 10, 5200, 1, False, "northeast_hba", 12, 4.40, 1),
    ("beauty", "Nizoral", "Nizoral Anti-Dandruff Shampoo with 1% Ketoconazole 7 fl oz", None, 6.9, 2.9, 1.7, 0.55, 15.84, "stable", 6, 4, 1700, 1, False, "northeast_hba", 12, 4.10, 1),
    ("beauty", "Vaseline", "Vaseline Intensive Care Body Lotion Advanced Repair 20.3 oz (Pack of 3)", "VASELINE IC ADV REPAIR 20.3OZ 3PK", 9.2, 8.4, 3.1, 4.3, 22.47, "dropping", 15, 9, 880, 3, False, "northeast_hba", 4, 9.20, 1),
    ("beauty", "Schick", "Schick Hydro Silk Sensitive Womens Razor Refills, 6 Count", None, 4.4, 3.9, 1.0, 0.16, 21.99, "stable", 0, 4, 1150, 1, False, "northeast_hba", 6, 6.40, 1),
    ("beauty", "Aquaphor", "Aquaphor Healing Ointment Advanced Therapy Skin Protectant 14 oz Jar", None, 4.2, 4.2, 4.0, 1.05, 18.48, "stable", 70, 8, 6100, 1, False, "northeast_hba", 12, 9.90, 1),
    ("beauty", "e.l.f.", "e.l.f. Poreless Putty Primer 0.74 oz", None, 2.6, 2.6, 1.6, 0.14, 10.00, "stable", 18, 6, 3900, 1, False, "northeast_hba", 12, 3.10, 1),
    ("beauty", "Axe", "AXE Body Spray Deodorant for Men Phoenix 4 oz", None, 6.1, 1.8, 1.8, 0.31, 6.98, "stable", 30, 12, 2200, 1, True, "northeast_hba", 12, 2.90, 1),
    ("beauty", "Thayers", "Thayers Alcohol-Free Witch Hazel Facial Toner Rose Petal 12 oz", None, 7.2, 2.5, 2.5, 0.93, 16.47, "volatile", 10, 6, 2700, 1, False, "northeast_hba", 12, 4.10, 1),
    # ---------------- household and cleaning
    ("household", "Tide", "Tide PODS Laundry Detergent Pacs Original Scent, 42 Count", "TIDE PODS ORIGINAL 42CT TUB", 8.5, 6.5, 5.0, 2.4, 19.99, "stable", 22, 14, 8600, 1, False, "northeast_hba", 4, 9.80, 1),
    ("household", "Persil", "Persil ProClean Discs Laundry Detergent Original, 38 Count", None, 8.3, 6.1, 4.7, 2.1, 17.97, "stable", 10, 8, 2900, 1, False, "northeast_hba", 4, 7.10, 1),
    ("household", "Cascade", "Cascade Platinum Plus Dishwasher Detergent Pods, 52 Count", "CASCADE PLAT PLUS ACTIONPACS 52CT", 8.9, 6.8, 4.1, 2.0, 24.99, "stable", 18, 9, 5200, 1, False, "northeast_hba", 4, 6.60, 1),
    ("household", "Mrs. Meyer's", "Mrs. Meyer's Clean Day Liquid Dish Soap Lemon Verbena 16 oz (Pack of 3)", "MRS MEYERS DISH SOAP LEMON VERBENA 16OZ", 8.4, 8.1, 2.9, 3.4, 13.47, "stable", 5, 7, 1400, 3, False, "northeast_hba", 6, 2.05, 1),
    ("household", "Scrub Daddy", "Scrub Daddy Scratch-Free Dish Sponge, 3 Count", None, 6.7, 4.4, 2.9, 0.22, 11.99, "stable", 25, 9, 6400, 1, False, "pacific_home", 12, 3.20, 1),
    ("household", "Affresh", "Affresh Washing Machine Cleaner, 6 Tablets", None, 5.7, 4.6, 1.8, 0.62, 11.98, "stable", 12, 6, 7200, 1, False, "pacific_home", 12, 2.70, 1),
    ("household", "OxiClean", "OxiClean Versatile Stain Remover Powder 5 lb", None, 7.7, 5.4, 9.1, 5.3, 13.48, "stable", 28, 7, 3300, 1, False, "northeast_hba", 4, 6.90, 1),
    ("household", "Swiffer", "Swiffer Sweeper Dry Sweeping Pad Refills, 52 Count", None, 10.5, 8.6, 4.4, 1.5, 13.94, "stable", 88, 10, 9100, 1, False, "northeast_hba", 4, 6.15, 1),
    ("household", "Bounce", "Bounce Dryer Sheets Outdoor Fresh, 240 Count", None, 9.5, 6.6, 3.7, 1.3, 9.94, "stable", 26, 12, 6900, 1, False, "northeast_hba", 6, 4.95, 1),
    ("household", "Glad", "Glad ForceFlex Tall Kitchen Drawstring Trash Bags 13 Gallon, 110 Count", None, 10.4, 9.2, 5.8, 6.1, 18.98, "stable", 24, 9, 5600, 1, False, "northeast_hba", 2, 9.60, 1),
    ("household", "Lysol", "Lysol Disinfecting Wipes Lemon & Lime Blossom 80 Count (Pack of 4)", "LYSOL WIPES LEMON LIME 80CT 4PK", 11.8, 9.6, 8.4, 5.9, 17.92, "stable", 20, 28, 12400, 4, False, "northeast_hba", 2, 9.40, 1),
    ("household", "Finish", "Finish Jet-Dry Rinse Aid Dishwasher Drying Agent 23 oz", None, 9.4, 4.3, 2.6, 1.7, 11.47, "stable", 16, 6, 2800, 1, False, "northeast_hba", 6, 3.90, 1),
    ("household", "The Laundress", "The Laundress Signature Detergent Classic 33.3 fl oz", None, 10.2, 4.6, 2.9, 2.4, 44.50, "stable", 0, 3, 310, 1, False, "pacific_home", 6, 17.25, 1),
    ("household", "Easy-Off", "Easy-Off Heavy Duty Oven Cleaner Aerosol Spray 14.5 oz", None, 9.1, 2.7, 2.7, 1.1, 8.47, "stable", 30, 8, 3900, 1, True, "northeast_hba", 12, 3.60, 1),
    # ---------------- kitchen and home
    ("kitchen", "OXO", "OXO Good Grips Swivel Vegetable Peeler", None, 8.6, 3.3, 1.0, 0.2, 11.99, "stable", 28, 7, 8100, 1, False, "pacific_home", 12, 3.55, 1),
    ("kitchen", "Rubbermaid", "Rubbermaid Brilliance Food Storage Containers 3.2 Cup, 2 Pack", "RUBBERMAID BRILLIANCE 3.2C 2PK", 8.1, 5.6, 5.4, 1.2, 15.99, "stable", 22, 8, 4200, 2, False, "pacific_home", 6, 5.05, 1),
    ("kitchen", "Lodge", "Lodge 10.25 Inch Cast Iron Pre-Seasoned Skillet", None, 16.1, 10.7, 2.1, 5.4, 24.90, "stable", 97, 9, 21000, 1, False, "pacific_home", 3, 13.90, 1),
    ("kitchen", "Pyrex", "Pyrex Prepware 2-Cup Glass Measuring Cup", None, 7.1, 5.3, 4.2, 1.2, 9.49, "stable", 26, 11, 6800, 1, False, "pacific_home", 6, 4.35, 1),
    ("kitchen", "Stasher", "Stasher Reusable Silicone Storage Bag Sandwich Size Clear", None, 8.3, 7.6, 0.6, 0.21, 12.99, "stable", 15, 5, 3400, 1, False, "pacific_home", 12, 3.75, 1),
    ("kitchen", "Joseph Joseph", "Joseph Joseph Nest Utensils Plus 5-Piece Kitchen Utensil Set with Storage Stand", None, 15.4, 5.6, 3.9, 1.5, 34.99, "stable", 0, 4, 780, 1, False, "pacific_home", 4, 12.60, 1),
    ("kitchen", "Zyliss", "Zyliss Lock N' Lift Manual Can Opener with Lid Lifter Magnet", None, 8.9, 3.4, 2.6, 0.58, 19.95, "stable", 6, 5, 1900, 1, False, "pacific_home", 6, 5.90, 1),
    ("kitchen", "OXO", "OXO Good Grips POP Container Airtight Food Storage 1.7 Qt", None, 7.6, 6.6, 4.4, 0.95, 17.95, "volatile", 24, 6, 5100, 1, False, "pacific_home", 6, 5.80, 1),
    ("kitchen", "Chef'n", "Chef'n FreshForce Citrus Juicer Lemon", None, 10.4, 3.6, 2.7, 0.7, 24.99, "stable", 3, 4, 1350, 1, False, "pacific_home", 6, 7.95, 1),
    ("kitchen", "Prepworks", "Prepworks by Progressive Collapsible Over-The-Sink Colander", None, 14.6, 9.8, 2.2, 0.9, 16.99, "stable", 8, 6, 1600, 1, False, "pacific_home", 6, 4.70, 1),
    ("kitchen", "Cuisipro", "Cuisipro Stainless Steel Measuring Spoon Set, 5 Piece", None, 6.2, 2.4, 1.1, 0.24, 14.95, "dropping", 4, 6, 950, 1, False, "pacific_home", 12, 4.20, 1),
    ("kitchen", "Bentgo", "Bentgo Kids Leak-Proof 5-Compartment Bento Lunch Box Blue", None, 8.7, 6.7, 2.1, 1.1, 27.99, "stable", 27, 19, 16000, 1, False, "pacific_home", 6, 12.50, 1),
    ("kitchen", "Dreamfarm", "Dreamfarm Supoon Sit Up Scraping Silicone Cooking Spoon", None, 11.6, 2.9, 1.9, 0.19, 14.95, "stable", 0, 3, 520, 1, False, "pacific_home", 12, 3.60, 1),
    ("kitchen", "Tovolo", "Tovolo Sphere Ice Molds Set of 2", None, 6.3, 3.4, 3.2, 0.42, 12.99, "stable", 14, 7, 2300, 2, False, "pacific_home", 12, 3.95, 1),
    # ---------------- toys and games (seasonal)
    ("toys", "LEGO", "LEGO Classic Medium Creative Brick Box 10696 Building Toy Set, 484 Pieces", None, 14.6, 10.2, 7.0, 2.6, 27.99, "stable", 99, 12, 31000, 1, False, "great_lakes_toys", 4, 21.40, 4),
    ("toys", "Mattel", "Mattel Games UNO Card Game", None, 5.7, 3.7, 0.8, 0.26, 6.99, "stable", 85, 18, 42000, 1, False, "great_lakes_toys", 24, 3.40, 24),
    ("toys", "Hasbro", "Hasbro Gaming Connect 4 Classic Grid Board Game", None, 10.6, 10.6, 2.1, 1.3, 9.97, "stable", 80, 11, 15000, 1, False, "great_lakes_toys", 6, 5.90, 6),
    ("toys", "Ravensburger", "Ravensburger Disney Villainous Strategy Board Game", None, 10.7, 10.7, 3.1, 2.3, 34.99, "stable", 14, 6, 2900, 1, False, "great_lakes_toys", 6, 8.90, 6),
    ("toys", "ThinkFun", "ThinkFun Gravity Maze Marble Run Brain Game and STEM Toy", None, 10.1, 8.1, 2.8, 1.6, 29.99, "stable", 10, 5, 3600, 1, False, "great_lakes_toys", 6, 5.95, 6),
    ("toys", "Melissa & Doug", "Melissa & Doug Farm Wooden Chunky Puzzle, 8 Pieces", None, 12.1, 9.1, 0.9, 0.95, 12.99, "stable", 22, 9, 4100, 1, False, "great_lakes_toys", 6, 5.60, 6),
    ("toys", "Funko", "Funko Pop! Star Wars The Mandalorian Grogu with Cookies Vinyl Figure", None, 6.4, 4.6, 3.6, 0.3, 12.99, "stable", 25, 22, 5200, 1, False, "great_lakes_toys", 6, 6.10, 6),
    ("toys", "Play-Doh", "Play-Doh Modeling Compound 10-Pack Case of Colors", "PLAY-DOH 10 PACK CASE OF COLORS", 7.9, 5.4, 2.6, 1.6, 7.99, "stable", 82, 14, 24000, 10, False, "great_lakes_toys", 8, 4.10, 8),
    ("toys", "Asmodee", "Spot It! Classic Card Game in Tin", None, 4.3, 4.3, 1.6, 0.31, 12.99, "stable", 16, 8, 3800, 1, False, "great_lakes_toys", 12, 4.35, 12),
    ("toys", "Crayola", "Crayola Light Up Tracing Pad Blue, Drawing Kit for Kids", None, 13.6, 10.8, 1.5, 1.4, 24.99, "stable", 24, 7, 6300, 1, False, "great_lakes_toys", 6, 8.60, 6),
    ("toys", "Hot Wheels", "Hot Wheels 20-Car Gift Pack of 1:64 Scale Vehicles", "HOT WHEELS 20 CAR GIFT PACK", 12.1, 7.6, 2.6, 1.7, 21.99, "stable", 75, 13, 19000, 20, False, "great_lakes_toys", 4, 13.20, 4),
    ("toys", "Magna-Tiles", "Magna-Tiles Classic 32-Piece Magnetic Construction Set", None, 12.1, 9.1, 2.4, 3.1, 49.99, "stable", 20, 5, 4400, 1, False, "great_lakes_toys", 4, 24.80, 4),
    ("toys", "Schleich", "Schleich Horse Club Hanoverian Foal Toy Figure", None, 4.1, 2.9, 1.3, 0.12, 6.49, "stable", 12, 6, 900, 1, False, "great_lakes_toys", 5, 3.30, 5),
    ("toys", "Learning Resources", "Learning Resources Spike The Fine Motor Hedgehog Toddler Toy", None, 6.9, 6.6, 4.9, 0.85, 14.99, "stable", 18, 6, 7800, 1, False, "great_lakes_toys", 6, 4.95, 6),
    ("toys", "Pokemon", "Pokemon TCG Scarlet & Violet Booster Bundle, 6 Booster Packs", "POKEMON TCG SV BOOSTER BUNDLE", 5.6, 3.9, 1.7, 0.31, 39.99, "dropping", 35, 14, 8800, 1, False, "great_lakes_toys", 10, 21.50, 10),
    ("toys", "Squishmallows", "Squishmallows Original 8-Inch Cam The Calico Cat Plush", None, 8.2, 7.1, 5.2, 0.33, 12.99, "stable", 28, 9, 5600, 1, False, "great_lakes_toys", 12, 5.25, 12),
    ("toys", "Exploding Kittens", "Exploding Kittens Original Edition Card Game", None, 6.4, 4.4, 1.5, 0.45, 19.99, "volatile", 26, 7, 9400, 1, False, "great_lakes_toys", 6, 6.60, 6),
    ("toys", "Peaceable Kingdom", "Peaceable Kingdom Hoot Owl Hoot Cooperative Board Game for Kids", None, 9.6, 9.6, 2.1, 1.25, 21.99, "stable", 0, 3, 640, 1, False, "great_lakes_toys", 6, 7.40, 6),
    # ---------------- grocery (often gated, expiration dated)
    ("grocery", "KIND", "KIND Bars Dark Chocolate Nuts & Sea Salt, 12 Count", None, 6.6, 5.1, 3.4, 1.2, 17.98, "stable", 26, 9, 14000, 1, False, "heartland_grocery_pet", 6, 9.60, 2),
    ("grocery", "Starbucks", "Starbucks K-Cup Coffee Pods Pike Place Roast, 22 Count", None, 7.4, 5.6, 4.4, 0.75, 17.48, "stable", 96, 11, 26000, 1, False, "heartland_grocery_pet", 6, 10.90, 2),
    ("grocery", "Bob's Red Mill", "Bob's Red Mill Super-Fine Almond Flour 16 oz", None, 8.1, 5.1, 2.6, 1.06, 9.99, "stable", 20, 8, 5100, 1, False, "heartland_grocery_pet", 4, 5.20, 2),
    ("grocery", "Liquid I.V.", "Liquid I.V. Hydration Multiplier Lemon Lime, 16 Stick Packs", None, 6.6, 4.1, 3.0, 0.65, 24.98, "stable", 28, 20, 38000, 1, False, "heartland_grocery_pet", 6, 11.90, 2),
    ("grocery", "Frank's RedHot", "Frank's RedHot Original Cayenne Pepper Hot Sauce 12 fl oz (Pack of 2)", "FRANKS REDHOT ORIGINAL 12OZ", 7.9, 5.1, 2.6, 1.9, 9.48, "stable", 15, 6, 2100, 2, False, "heartland_grocery_pet", 12, 2.60, 2),
    ("grocery", "Twinings", "Twinings English Breakfast Black Tea Bags, 100 Count", None, 6.2, 5.3, 3.1, 0.6, 15.49, "stable", 12, 5, 3300, 1, False, "heartland_grocery_pet", 6, 3.40, 2),
    ("grocery", "Maldon", "Maldon Sea Salt Flakes 8.5 oz Box", None, 5.6, 3.6, 1.9, 0.6, 7.48, "stable", 24, 9, 9700, 1, False, "heartland_grocery_pet", 12, 3.10, 2),
    ("grocery", "Yogi", "Yogi Tea Bedtime Herbal Tea, 16 Tea Bags (Pack of 6)", "YOGI TEA BEDTIME 16CT", 8.1, 5.6, 5.2, 0.95, 23.94, "stable", 22, 8, 4600, 6, False, "heartland_grocery_pet", 6, 3.05, 2),
    ("grocery", "Primal Kitchen", "Primal Kitchen Avocado Oil Mayo 12 fl oz", None, 5.1, 2.9, 2.9, 0.98, 12.48, "stable", 10, 5, 2900, 1, False, "heartland_grocery_pet", 6, 4.05, 2),
    # ---------------- pet supplies
    ("pet", "Greenies", "Greenies Original Regular Natural Dental Dog Treats 12 oz, 12 Count", None, 8.6, 5.6, 2.6, 0.85, 21.98, "stable", 24, 9, 11000, 1, False, "heartland_grocery_pet", 6, 10.40, 2),
    ("pet", "KONG", "KONG Classic Dog Toy Medium", None, 5.9, 3.6, 2.6, 0.31, 13.99, "stable", 92, 10, 17000, 1, False, "heartland_grocery_pet", 6, 6.20, 2),
    ("pet", "Earth Rated", "Earth Rated Dog Poop Bags Lavender Scented, 270 Count", None, 5.6, 4.6, 3.1, 0.8, 13.99, "stable", 20, 26, 29000, 1, False, "heartland_grocery_pet", 6, 5.20, 2),
    ("pet", "Temptations", "Temptations Classic Crunchy and Soft Cat Treats Tasty Chicken 30 oz Tub", None, 6.6, 6.6, 7.6, 2.1, 14.98, "stable", 29, 10, 13000, 1, False, "heartland_grocery_pet", 4, 7.40, 2),
    ("pet", "Outward Hound", "Outward Hound Fun Feeder Slo Bowl Slow Feeder Dog Bowl Large", None, 11.8, 11.8, 2.5, 0.7, 14.99, "stable", 20, 8, 9200, 1, False, "heartland_grocery_pet", 6, 4.60, 2),
    ("pet", "Zesty Paws", "Zesty Paws Probiotic Bites for Dogs Pumpkin, 90 Soft Chews", None, 3.6, 3.6, 5.1, 0.85, 26.97, "stable", 8, 5, 6100, 1, False, "heartland_grocery_pet", 6, 9.10, 2),
    ("pet", "Benebone", "Benebone Wishbone Durable Dog Chew Toy Bacon Medium", None, 7.6, 5.1, 1.3, 0.4, 13.95, "stable", 14, 5, 5400, 1, False, "heartland_grocery_pet", 6, 2.95, 2),
    ("pet", "Chuckit!", "Chuckit! Ultra Ball Dog Toy Medium 2.5 Inch, 2 Pack", "CHUCKIT ULTRA BALL MED 2PK", 6.1, 4.1, 2.6, 0.33, 10.49, "dip", 27, 9, 12000, 2, False, "heartland_grocery_pet", 6, 4.10, 2),
    ("pet", "Catit", "Catit Senses 2.0 Digger Interactive Cat Feeder Toy", None, 10.2, 8.3, 7.6, 1.5, 21.99, "stable", 5, 4, 1300, 1, False, "heartland_grocery_pet", 4, 7.10, 2),
]

# Products with deliberately awkward data, to exercise fallbacks.
_NO_STATS = {2, 37}        # stats object missing: values come from csv history
_NO_DIMS = {44}            # package dimensions missing: conservative defaults + flag


def upc_check_digit(body: str) -> str:
    digits = [int(c) for c in body]
    total = sum(digits[0::2]) * 3 + sum(digits[1::2])
    return str((10 - total % 10) % 10)


def make_upc(index: int) -> str:
    body = f"0850{index:07d}"
    return body + upc_check_digit(body)


def make_asin(index: int) -> str:
    return f"B0SMPL{index:04d}"


def catalog() -> list[dict[str, Any]]:
    """The sample table as dicts, with generated ASIN and UPC."""
    keys = ["cat", "brand", "title", "supplier_title", "L", "W", "H", "lb", "avg_price", "pattern", "amazon_pct",
            "fba_offers", "monthly_sold", "n_items", "hazmat", "supplier", "case_pack", "each_cost", "moq"]
    rows = []
    for i, values in enumerate(_P, start=1):
        row = dict(zip(keys, values))
        row["index"] = i
        row["asin"] = make_asin(i)
        row["upc"] = make_upc(i)
        if not row["supplier_title"]:
            row["supplier_title"] = row["title"].upper().replace(",", "")[:90]
        rows.append(row)
    return rows


def _price_series(row: dict[str, Any], rng: random.Random, days: int = 150, step: int = 2) -> list[tuple[int, float]]:
    """(days ago, price) points, oldest first."""
    avg, pattern = row["avg_price"], row["pattern"]
    points = []
    for ago in range(days, -1, -step):
        noise = rng.uniform(-0.012, 0.012)
        if pattern == "volatile":
            factor = 1.0 + 0.10 * math.sin(ago / 9.0) + noise
            if 34 <= ago <= 44:
                factor = 0.70 + noise      # a deep, short price war inside the 90-day window
        elif pattern == "dropping":
            factor = 1.08 + noise if ago > 24 else 1.08 - (24 - ago) * 0.0135 + noise
        elif pattern == "dip":
            factor = 1.03 + noise if ago > 12 else 0.90 + noise
        else:
            factor = 1.0 + noise
            if 50 <= ago <= 53:
                factor = 0.94 + noise
        points.append((ago, round(avg * factor, 2)))
    return points


def build_product(row: dict[str, Any], now: dt.datetime | None = None) -> dict[str, Any]:
    """One sample product in raw Keepa format (csv history in Keepa minutes and integer cents, stats object)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    now_min = K.datetime_to_keepa_minutes(now)
    rng = random.Random(1000 + row["index"])
    series = _price_series(row, rng)

    def minutes(ago_days: float) -> int:
        return now_min - int(ago_days * 1440)

    buybox, new, amazon, rank, count_new = [], [], [], [], []
    pct = row["amazon_pct"]
    base_rank = max(int(2_600_000 / (row["monthly_sold"] ** 0.95)), 40)
    for ago, price in series:
        cents = int(round(price * 100))
        buybox += [minutes(ago), cents, 0]
        new += [minutes(ago), int(cents * 0.985)]
        rank += [minutes(ago), int(base_rank * rng.uniform(0.75, 1.3))]
        count_new += [minutes(ago), row["fba_offers"] + rng.randint(1, 4)]
    # Amazon itself: out of stock at the start of every 30-day block, in stock for the last `pct` percent of it
    amazon_cents = int(round(row["avg_price"] * 99))
    for block_start in range(150, 0, -30):
        if pct >= 100:
            amazon += [minutes(block_start), amazon_cents]
        elif pct <= 0:
            amazon += [minutes(block_start), -1]
        else:
            amazon += [minutes(block_start), -1, minutes(block_start - 30 * (1 - pct / 100.0)), amazon_cents]

    csv_data: list[list[int] | None] = [None] * 34
    csv_data[K.CSV_AMAZON] = amazon
    csv_data[K.CSV_NEW] = new
    csv_data[K.CSV_SALES_RANK] = rank
    csv_data[K.CSV_COUNT_NEW] = count_new
    csv_data[K.CSV_BUY_BOX_SHIPPING] = buybox

    root_id, root_name = ROOT_CATEGORIES[row["cat"]]
    product: dict[str, Any] = {
        "asin": row["asin"],
        "title": row["title"],
        "brand": row["brand"],
        "rootCategory": root_id,
        "categoryTree": [{"catId": root_id, "name": root_name}],
        "upcList": [row["upc"]],
        "eanList": [],
        "packageLength": int(round(row["L"] * 25.4)),
        "packageWidth": int(round(row["W"] * 25.4)),
        "packageHeight": int(round(row["H"] * 25.4)),
        "packageWeight": int(round(row["lb"] * 453.592)),
        "numberOfItems": row["n_items"],
        "packageQuantity": 1,
        "hazardousMaterialType": "ORM-D" if row["hazmat"] else None,
        "monthlySold": row["monthly_sold"],
        "lastUpdate": now_min - 180,
        "csv": csv_data,
        "isSample": True,
    }
    if row["index"] in _NO_DIMS:
        for key in ("packageLength", "packageWidth", "packageHeight", "packageWeight"):
            product[key] = 0
    if row["index"] in _NO_STATS:
        return product

    bb_hist = K.decode_history(buybox, triple=True)
    new_hist = K.decode_history(new)
    amazon_hist = K.decode_history(amazon)

    def cents(value: float | None) -> int:
        return -1 if value is None else int(round(value * 100))

    def arr(fill: Any = -1) -> list[Any]:
        return [fill] * 34

    current, avg90, lo, hi, oos = arr(), arr(), arr(None), arr(None), arr(-1)
    current[K.CSV_BUY_BOX_SHIPPING] = cents(K.latest_value(bb_hist))
    current[K.CSV_NEW] = cents(K.latest_value(new_hist))
    current[K.CSV_AMAZON] = cents(K.latest_value(amazon_hist))
    current[K.CSV_SALES_RANK] = rank[-1]
    current[K.CSV_COUNT_NEW] = count_new[-1]
    avg90[K.CSV_BUY_BOX_SHIPPING] = cents(K.weighted_average(bb_hist, 90, now))
    avg90[K.CSV_NEW] = cents(K.weighted_average(new_hist, 90, now))
    avg90[K.CSV_SALES_RANK] = base_rank
    lo[K.CSV_BUY_BOX_SHIPPING] = [now_min - 60000, cents(K.window_min(bb_hist, 90, now))]
    hi[K.CSV_BUY_BOX_SHIPPING] = [now_min - 30000, cents(K.window_max(bb_hist, 90, now))]
    lo[K.CSV_NEW] = [now_min - 60000, cents(K.window_min(new_hist, 90, now))]
    hi[K.CSV_NEW] = [now_min - 30000, cents(K.window_max(new_hist, 90, now))]
    oos[K.CSV_AMAZON] = int(round(100 - K.in_stock_pct(amazon_hist, 90, now)))
    product["stats"] = {
        "current": current,
        "avg90": avg90,
        "minInInterval": lo,
        "maxInInterval": hi,
        "outOfStockPercentage90": oos,
        "buyBoxPrice": current[K.CSV_BUY_BOX_SHIPPING],
        "buyBoxShipping": 0,
        "buyBoxIsFBA": True,
        "offerCountFBA": row["fba_offers"],
        "offerCountFBM": count_new[-1] - row["fba_offers"],
        "totalOfferCount": count_new[-1],
        "salesRankDrops30": int(row["monthly_sold"] * 0.6),
    }
    return product


def build_all(now: dt.datetime | None = None) -> list[dict[str, Any]]:
    return [build_product(row, now) for row in catalog()]


# ------------------------------------------------------- sample supplier files
def _supplier_rows(supplier: str) -> list[dict[str, Any]]:
    return [row for row in catalog() if row["supplier"] == supplier]


def write_sample_files(directory: Path) -> list[Path]:
    """Write the sample price lists (three CSV, one XLSX, each with different headers) and a watchlist."""
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    # 1. HBA wholesaler: case pricing, MOQ in cases, plus rows that must be skipped without stopping the import
    path = directory / "northeast_hba_pricelist.csv"
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["UPC", "Description", "Brand", "Case Pack", "Case Cost", "MOQ"])
        for row in _supplier_rows("northeast_hba"):
            w.writerow([row["upc"], row["supplier_title"], row["brand"], row["case_pack"],
                        f"{row['each_cost'] * row['case_pack']:.2f}", row["moq"]])
        w.writerow(["N/A", "DISPLAY SHIPPER ASSORTED", "Various", 24, "48.00", 1])        # bad UPC
        w.writerow(["085099999990", "COLGATE TOTAL WHITENING 5.1OZ", "Colgate", 24, "", 1])  # missing cost
        w.writerow([make_upc(9001), "DISCONTINUED BODY WASH 18OZ", "Generic", 6, "13.50", 1])  # not on Amazon
    written.append(path)

    # 2. Toy distributor: Excel file, unit pricing, MOQ in units
    import pandas as pd

    path = directory / "great_lakes_toys_pricelist.xlsx"
    frame = pd.DataFrame(
        [
            {
                "Item UPC": row["upc"], "Product Name": row["supplier_title"], "Mfr": row["brand"],
                "Units/Case": row["case_pack"], "Unit Price": row["each_cost"], "Min Order Qty": row["moq"],
            }
            for row in _supplier_rows("great_lakes_toys")
        ]
    )
    frame["Item UPC"] = frame["Item UPC"].astype(str)
    frame.to_excel(path, index=False, sheet_name="Price List")
    written.append(path)

    # 3. Kitchen supplier: lower-case headers, dollar signs in the price column
    path = directory / "pacific_home_pricelist.csv"
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["upc_code", "item", "brand_name", "pack", "case_price", "min_cases"])
        for row in _supplier_rows("pacific_home"):
            w.writerow([row["upc"], row["supplier_title"], row["brand"], row["case_pack"],
                        f"${row['each_cost'] * row['case_pack']:,.2f}", row["moq"]])
    written.append(path)

    # 4. Grocery and pet supplier
    path = directory / "heartland_grocery_pet_pricelist.csv"
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Barcode", "Item Description", "Vendor", "Case Qty", "Case $", "Min Cases"])
        for row in _supplier_rows("heartland_grocery_pet"):
            w.writerow([row["upc"], row["supplier_title"], row["brand"], row["case_pack"],
                        f"{row['each_cost'] * row['case_pack']:.2f}", row["moq"]])
    written.append(path)

    # 5. Watchlist: codes we already know a cost for (ASIN or UPC)
    rows = catalog()
    path = directory / "watchlist.csv"
    with path.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["code", "cost", "notes"])
        by_title = {row["title"].split()[0]: row for row in rows}
        w.writerow([by_title["Nizoral"]["asin"], "3.60", "Seen cheaper at a closeout seller"])
        w.writerow([by_title["Zyliss"]["upc"], "5.40", "Quote from a trade show contact"])
        w.writerow([by_title["Schick"]["asin"], "5.90", "Liquidation lot, 60 units"])
        w.writerow(["B0NOTREAL1", "3.00", "Bad code on purpose: must be skipped, not crash"])
    written.append(path)
    return written
