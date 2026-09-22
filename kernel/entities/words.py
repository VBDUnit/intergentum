# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Словари слов-якорей идентификаторов (арх 005 «Словари слов»).

Существительные (≥1024: фрукты, города, животные, минералы, растения, предметы, реки, ремёсла) и
прилагательные (≥256). Слова: строчная латиница, без дефисов, длина ≤ 8, произносимые; слова-префиксы
видов (msg, chunk, …) в словари не входят; прилагательные не совпадают с существительными.
Словари можно пополнять в любой версии — идентификаторы остаются строками, ничего не «декодируется».
Инварианты словарей проверяет `validate_words()` при импорте пакета (валидация при сборке — по канону).
"""

#: Существительные: 1204 (10 бит случайности при ≥1024).
NOUNS = (
    'apple', 'apricot', 'avocado', 'banana', 'berry', 'cherry', 'citron', 'coconut', 'currant', 'damson',
    'date', 'durian', 'elder', 'fig', 'grape', 'guava', 'jujube', 'kiwi', 'kumquat', 'lemon', 'lime', 'lychee',
    'mango', 'melon', 'mulberry', 'nectar', 'olive', 'orange', 'papaya', 'peach', 'pear', 'pecan', 'plum',
    'pomelo', 'quince', 'raisin', 'rambutan', 'sloe', 'tamarind', 'tangelo', 'walnut', 'almond', 'cashew',
    'chestnut', 'hazel', 'peanut', 'acorn', 'barley', 'corn', 'millet', 'oat', 'rice', 'rye', 'wheat',
    'sorghum', 'quinoa', 'lentil', 'bean', 'pea', 'soy', 'basil', 'thyme', 'sage', 'mint', 'dill', 'fennel',
    'clove', 'nutmeg', 'pepper', 'ginger', 'garlic', 'onion', 'leek', 'chive', 'shallot', 'celery', 'carrot',
    'radish', 'turnip', 'beet', 'potato', 'yam', 'taro', 'cassava', 'pumpkin', 'squash', 'gourd', 'marrow',
    'cucumber', 'tomato', 'eggplant', 'okra', 'spinach', 'kale', 'chard', 'lettuce', 'cabbage', 'sprout',
    'endive', 'rocket', 'cress', 'parsley', 'chervil', 'lovage', 'london', 'paris', 'berlin', 'madrid', 'rome',
    'lisbon', 'dublin', 'oslo', 'bergen', 'helsinki', 'tallinn', 'riga', 'vilnius', 'warsaw', 'prague',
    'vienna', 'zurich', 'geneva', 'bern', 'milan', 'turin', 'genoa', 'naples', 'venice', 'florence', 'bologna',
    'palermo', 'athens', 'sofia', 'belgrade', 'zagreb', 'sarajevo', 'skopje', 'tirana', 'ankara', 'istanbul',
    'izmir', 'tbilisi', 'yerevan', 'baku', 'tehran', 'cairo', 'tunis', 'algiers', 'rabat', 'dakar', 'lagos',
    'accra', 'abuja', 'nairobi', 'kampala', 'kigali', 'lusaka', 'harare', 'maputo', 'luanda', 'windhoek',
    'pretoria', 'durban', 'cape', 'lima', 'quito', 'bogota', 'caracas', 'havana', 'kingston', 'nassau',
    'panama', 'managua', 'mexico', 'dallas', 'austin', 'houston', 'denver', 'boston', 'chicago', 'detroit',
    'toronto', 'ottawa', 'montreal', 'quebec', 'halifax', 'seattle', 'portland', 'oakland', 'phoenix', 'tucson',
    'tulsa', 'omaha', 'topeka', 'lincoln', 'memphis', 'atlanta', 'miami', 'tampa', 'orlando', 'raleigh',
    'richmond', 'norfolk', 'newark', 'albany', 'buffalo', 'hartford', 'salem', 'boise', 'helena', 'fargo',
    'bismarck', 'pierre', 'madison', 'lansing', 'tokyo', 'osaka', 'kyoto', 'nara', 'kobe', 'sendai', 'sapporo',
    'nagoya', 'seoul', 'busan', 'daegu', 'beijing', 'nanjing', 'wuhan', 'xian', 'chengdu', 'harbin', 'hanoi',
    'hue', 'saigon', 'bangkok', 'phuket', 'manila', 'cebu', 'davao', 'jakarta', 'bandung', 'bali', 'medan',
    'taipei', 'delhi', 'mumbai', 'pune', 'goa', 'jaipur', 'agra', 'kochi', 'kolkata', 'patna', 'dhaka',
    'lahore', 'karachi', 'kabul', 'thimphu', 'lion', 'tiger', 'leopard', 'jaguar', 'puma', 'lynx', 'ocelot',
    'cheetah', 'cougar', 'caracal', 'serval', 'bobcat', 'wolf', 'fox', 'jackal', 'coyote', 'dingo', 'hyena',
    'bear', 'panda', 'koala', 'otter', 'badger', 'weasel', 'ermine', 'marten', 'ferret', 'mink', 'stoat',
    'polecat', 'deer', 'elk', 'moose', 'caribou', 'reindeer', 'antelope', 'gazelle', 'impala', 'eland', 'kudu',
    'oryx', 'gnu', 'bison', 'yak', 'ox', 'horse', 'pony', 'donkey', 'mule', 'zebra', 'tapir', 'rhino', 'hippo',
    'giraffe', 'okapi', 'camel', 'llama', 'alpaca', 'vicuna', 'guanaco', 'rabbit', 'hare', 'pika', 'beaver',
    'marmot', 'squirrel', 'gopher', 'vole', 'lemming', 'hamster', 'gerbil', 'mouse', 'rat', 'shrew', 'mole',
    'hedgehog', 'bat', 'sloth', 'anteater', 'pangolin', 'aardvark', 'opossum', 'wombat', 'wallaby', 'kangaroo',
    'numbat', 'quokka', 'eagle', 'hawk', 'falcon', 'kite', 'osprey', 'harrier', 'kestrel', 'merlin', 'buzzard',
    'condor', 'vulture', 'owl', 'raven', 'crow', 'rook', 'jay', 'magpie', 'jackdaw', 'starling', 'thrush',
    'robin', 'wren', 'finch', 'linnet', 'siskin', 'sparrow', 'bunting', 'lark', 'pipit', 'swift', 'swallow',
    'martin', 'heron', 'egret', 'stork', 'crane', 'ibis', 'pelican', 'gannet', 'puffin', 'gull', 'tern', 'skua',
    'auk', 'penguin', 'petrel', 'duck', 'goose', 'swan', 'teal', 'wigeon', 'pintail', 'shoveler', 'eider',
    'scoter', 'grebe', 'loon', 'pigeon', 'dove', 'quail', 'grouse', 'pheasant', 'turkey', 'peacock', 'parrot',
    'macaw', 'cockatoo', 'lorikeet', 'budgie', 'toucan', 'hornbill', 'hoopoe', 'roller', 'cuckoo', 'nightjar',
    'hummer', 'sunbird', 'oriole', 'tanager', 'warbler', 'vireo', 'salmon', 'trout', 'char', 'grayling', 'pike',
    'perch', 'zander', 'walleye', 'bass', 'carp', 'tench', 'bream', 'roach', 'rudd', 'dace', 'chub', 'barbel',
    'loach', 'minnow', 'gudgeon', 'catfish', 'eel', 'lamprey', 'sturgeon', 'herring', 'sardine', 'anchovy',
    'mackerel', 'tuna', 'bonito', 'marlin', 'sailfish', 'cod', 'haddock', 'hake', 'pollock', 'whiting', 'ling',
    'halibut', 'turbot', 'plaice', 'sole', 'flounder', 'dab', 'skate', 'ray', 'shark', 'dogfish', 'mako',
    'thresher', 'wrasse', 'blenny', 'goby', 'mullet', 'snapper', 'grouper', 'porgy', 'tilapia', 'guppy',
    'tetra', 'danio', 'barb', 'molly', 'platy', 'discus', 'angel', 'oscar', 'cichlid', 'koi', 'crab', 'lobster',
    'shrimp', 'prawn', 'krill', 'crayfish', 'squid', 'octopus', 'cuttle', 'nautilus', 'clam', 'mussel',
    'oyster', 'scallop', 'cockle', 'whelk', 'limpet', 'conch', 'abalone', 'urchin', 'star', 'quartz', 'jasper',
    'agate', 'onyx', 'opal', 'garnet', 'topaz', 'beryl', 'emerald', 'ruby', 'sapphire', 'diamond', 'spinel',
    'zircon', 'amber', 'jet', 'coral', 'pearl', 'jade', 'nephrite', 'obsidian', 'flint', 'chert', 'basalt',
    'granite', 'gneiss', 'schist', 'slate', 'marble', 'gypsum', 'halite', 'calcite', 'dolomite', 'fluorite',
    'apatite', 'feldspar', 'mica', 'talc', 'pyrite', 'galena', 'cinnabar', 'bauxite', 'copper', 'iron',
    'nickel', 'cobalt', 'zinc', 'tin', 'lead', 'silver', 'gold', 'platinum', 'bismuth', 'titanium', 'chromium',
    'tungsten', 'oak', 'elm', 'ash', 'beech', 'birch', 'alder', 'maple', 'linden', 'willow', 'poplar', 'aspen',
    'rowan', 'holly', 'yew', 'fir', 'pine', 'spruce', 'larch', 'cedar', 'cypress', 'juniper', 'sequoia',
    'redwood', 'hemlock', 'ginkgo', 'magnolia', 'laurel', 'myrtle', 'acacia', 'baobab', 'teak', 'mahogany',
    'ebony', 'rosewood', 'sandal', 'balsa', 'bamboo', 'palm', 'mangrove', 'eucalypt', 'banyan', 'tamarisk',
    'rose', 'lily', 'tulip', 'daisy', 'poppy', 'iris', 'orchid', 'violet', 'pansy', 'peony', 'dahlia', 'aster',
    'zinnia', 'marigold', 'lupin', 'foxglove', 'lavender', 'jasmine', 'lilac', 'wisteria', 'clematis',
    'begonia', 'fuchsia', 'geranium', 'petunia', 'primrose', 'crocus', 'daffodil', 'snowdrop', 'bluebell',
    'cowslip', 'clover', 'thistle', 'nettle', 'bramble', 'fern', 'moss', 'lichen', 'reed', 'rush', 'sedge',
    'heather', 'gorse', 'broom', 'ivy', 'anvil', 'hammer', 'chisel', 'plane', 'saw', 'drill', 'lathe', 'vice',
    'file', 'rasp', 'awl', 'mallet', 'spanner', 'wrench', 'pliers', 'clamp', 'level', 'compass', 'ruler',
    'square', 'gauge', 'caliper', 'bevel', 'scribe', 'plumb', 'trowel', 'spade', 'shovel', 'rake', 'hoe',
    'scythe', 'sickle', 'fork', 'bucket', 'barrel', 'basket', 'crate', 'chest', 'trunk', 'hamper', 'pannier',
    'satchel', 'wallet', 'purse', 'pouch', 'quiver', 'sheath', 'scabbard', 'lantern', 'candle', 'torch',
    'beacon', 'lamp', 'lens', 'prism', 'mirror', 'window', 'portal', 'gate', 'bridge', 'tower', 'turret',
    'keep', 'bastion', 'rampart', 'moat', 'ditch', 'trench', 'dam', 'weir', 'lock', 'canal', 'harbour', 'quay',
    'jetty', 'pier', 'wharf', 'dock', 'berth', 'marina', 'anchor', 'rudder', 'keel', 'mast', 'sail', 'rigging',
    'yard', 'boom', 'spar', 'tiller', 'helm', 'oar', 'paddle', 'cabin', 'galley', 'hold', 'bilge', 'saddle',
    'bridle', 'stirrup', 'halter', 'harness', 'yoke', 'collar', 'rein', 'whip', 'spur', 'paddock', 'stable',
    'manger', 'trough', 'hayloft', 'wagon', 'cart', 'chariot', 'sled', 'sleigh', 'barrow', 'trolley',
    'rickshaw', 'carriage', 'coach', 'caravan', 'tractor', 'combine', 'plough', 'violin', 'viola', 'cello',
    'harp', 'lute', 'lyre', 'zither', 'dulcimer', 'banjo', 'mandolin', 'guitar', 'ukulele', 'sitar', 'oud',
    'koto', 'flute', 'piccolo', 'oboe', 'bassoon', 'clarinet', 'horn', 'trumpet', 'cornet', 'trombone', 'tuba',
    'bugle', 'whistle', 'recorder', 'bagpipe', 'drum', 'tabor', 'tambour', 'cymbal', 'gong', 'bell', 'chime',
    'triangle', 'marimba', 'glocken', 'celesta', 'piano', 'organ', 'biscuit', 'bagel', 'muffin', 'scone',
    'waffle', 'pancake', 'crumpet', 'pretzel', 'brioche', 'baguette', 'focaccia', 'pita', 'naan', 'cheddar',
    'brie', 'gouda', 'edam', 'feta', 'ricotta', 'paneer', 'halloumi', 'stilton', 'gruyere', 'emmental', 'comte',
    'manchego', 'pecorino', 'pasta', 'noodle', 'dumpling', 'ravioli', 'gnocchi', 'risotto', 'paella', 'pilaf',
    'couscous', 'polenta', 'porridge', 'gruel', 'broth', 'stew', 'soup', 'chowder', 'bisque', 'goulash',
    'curry', 'tagine', 'kebab', 'satay', 'skewer', 'cutlet', 'steak', 'roast', 'brisket', 'mercury', 'venus',
    'earth', 'mars', 'jupiter', 'saturn', 'uranus', 'neptune', 'pluto', 'ceres', 'vesta', 'pallas', 'juno',
    'hygiea', 'eris', 'sun', 'moon', 'comet', 'meteor', 'nebula', 'galaxy', 'quasar', 'pulsar', 'nova',
    'aurora', 'zenith', 'nadir', 'orbit', 'eclipse', 'equinox', 'nile', 'congo', 'niger', 'zambezi', 'limpopo',
    'volga', 'danube', 'rhine', 'rhone', 'loire', 'seine', 'elbe', 'oder', 'vistula', 'thames', 'severn',
    'shannon', 'tagus', 'ebro', 'douro', 'tiber', 'arno', 'po', 'dnieper', 'don', 'ural', 'ob', 'yenisei',
    'lena', 'amur', 'indus', 'ganges', 'mekong', 'yangtze', 'murray', 'darling', 'amazon', 'parana', 'orinoco',
    'yukon', 'fraser', 'hudson', 'colorado', 'breeze', 'gale', 'zephyr', 'sirocco', 'mistral', 'chinook',
    'monsoon', 'typhoon', 'cyclone', 'squall', 'gust', 'draft', 'whirl', 'vortex', 'eddy', 'cotton', 'linen',
    'silk', 'wool', 'satin', 'velvet', 'denim', 'tweed', 'flannel', 'canvas', 'burlap', 'felt', 'lace',
    'muslin', 'chiffon', 'taffeta', 'baker', 'brewer', 'butcher', 'cooper', 'draper', 'farrier', 'fletcher',
    'glazier', 'mason', 'miller', 'potter', 'sawyer', 'tanner', 'tailor', 'weaver', 'smith', 'wright', 'carter',
    'chandler', 'falconer', 'forester', 'gardener', 'herder', 'hunter', 'miner', 'sailor', 'shepherd',
    'skipper', 'pilot', 'ranger', 'scout', 'guide', 'porter', 'courier', 'herald', 'bard', 'minstrel', 'jester',
    'clerk', 'monk', 'kettle', 'teapot', 'saucer', 'platter', 'ladle', 'whisk', 'spatula', 'grater', 'sieve',
    'funnel', 'mortar', 'pestle', 'skillet', 'griddle', 'wok', 'pitcher', 'goblet', 'tankard', 'flask',
    'decanter', 'carafe', 'jug', 'vial', 'ampoule', 'beaker', 'crucible', 'retort', 'tongs', 'bellows',
    'pillow', 'blanket', 'quilt', 'duvet', 'mattress', 'cushion', 'bolster', 'curtain', 'drape', 'blind',
    'shutter', 'awning', 'canopy', 'tent', 'lodge', 'cottage', 'villa', 'manor', 'castle', 'palace', 'temple',
    'shrine', 'chapel', 'abbey', 'priory', 'cloister', 'grange', 'barn', 'silo', 'mill', 'forge', 'kiln',
    'smithy', 'foundry', 'quarry', 'mine', 'shaft', 'tunnel', 'cavern', 'grotto', 'cave', 'burrow', 'den',
    'lair', 'nest', 'hive', 'warren', 'roost', 'eyrie', 'coop', 'hutch', 'kennel', 'sty', 'pen', 'fold',
    'corral', 'ranch', 'farm', 'orchard', 'vineyard', 'meadow', 'pasture', 'prairie', 'steppe', 'tundra',
    'taiga', 'savanna', 'jungle', 'forest', 'woodland', 'grove', 'copse', 'thicket', 'heath', 'moor', 'marsh',
    'bog', 'fen', 'swamp', 'lagoon', 'estuary', 'delta', 'bay', 'cove', 'inlet', 'fjord', 'strait', 'sound',
    'channel', 'reef', 'atoll', 'island', 'isle', 'islet', 'headland', 'cliff', 'bluff', 'crag', 'ridge',
    'peak', 'summit', 'crest', 'col', 'gorge', 'canyon', 'valley', 'dale', 'glen', 'dell', 'hollow', 'basin',
    'plateau', 'mesa', 'butte', 'dune', 'drift', 'glacier', 'icefall', 'crevasse', 'moraine', 'sonnet',
    'ballad', 'ode', 'elegy', 'epic', 'saga', 'fable', 'myth', 'legend', 'riddle', 'proverb', 'motto', 'slogan',
    'anthem', 'carol', 'hymn', 'chess', 'draughts', 'domino', 'tarot', 'dice', 'marbles', 'yoyo', 'puzzle',
    'jigsaw', 'tangram', 'spinner', 'hoop', 'skittle',
)

#: Прилагательные: 316 (8 бит случайности при ≥256).
ADJECTIVES = (
    'red', 'blue', 'green', 'azure', 'beige', 'black', 'brown', 'cream', 'crimson', 'cyan', 'gray', 'indigo',
    'ivory', 'khaki', 'magenta', 'maroon', 'navy', 'ochre', 'pink', 'purple', 'rust', 'scarlet', 'tan', 'umber',
    'white', 'yellow', 'bright', 'dark', 'pale', 'deep', 'dim', 'faint', 'vivid', 'clear', 'murky', 'big',
    'small', 'tiny', 'huge', 'vast', 'wide', 'narrow', 'tall', 'short', 'long', 'brief', 'broad', 'slim',
    'thick', 'thin', 'bulky', 'petite', 'hot', 'cold', 'warm', 'cool', 'icy', 'frosty', 'snowy', 'sunny',
    'rainy', 'windy', 'stormy', 'foggy', 'misty', 'humid', 'arid', 'dry', 'wet', 'damp', 'quick', 'slow',
    'fast', 'rapid', 'brisk', 'lazy', 'idle', 'busy', 'calm', 'quiet', 'loud', 'silent', 'noisy', 'soft',
    'hard', 'firm', 'gentle', 'happy', 'merry', 'jolly', 'cheery', 'glad', 'funny', 'witty', 'clever', 'smart',
    'wise', 'keen', 'sharp', 'dull', 'blunt', 'brave', 'bold', 'daring', 'plucky', 'gallant', 'valiant',
    'hardy', 'sturdy', 'tough', 'rugged', 'robust', 'stout', 'burly', 'wiry', 'lean', 'lithe', 'kind', 'good',
    'nice', 'sweet', 'tender', 'mild', 'meek', 'humble', 'modest', 'polite', 'civil', 'cordial', 'genial',
    'hearty', 'old', 'young', 'new', 'fresh', 'ancient', 'antique', 'modern', 'early', 'late', 'prompt',
    'punctual', 'timely', 'eager', 'ready', 'alert', 'awake', 'round', 'oval', 'flat', 'curved', 'bent',
    'twisted', 'spiral', 'coiled', 'solid', 'dense', 'loose', 'tight', 'snug', 'cozy', 'smooth', 'rough',
    'silky', 'furry', 'fluffy', 'fuzzy', 'woolly', 'bristly', 'spiky', 'prickly', 'bumpy', 'lumpy', 'grainy',
    'sandy', 'salty', 'sour', 'bitter', 'tangy', 'spicy', 'zesty', 'peppery', 'savory', 'mellow', 'rich',
    'creamy', 'crispy', 'crunchy', 'chewy', 'lucky', 'perky', 'peppy', 'zippy', 'nimble', 'agile', 'spry',
    'deft', 'adroit', 'handy', 'able', 'apt', 'fit', 'whole', 'entire', 'royal', 'noble', 'regal', 'lordly',
    'grand', 'stately', 'lofty', 'proud', 'august', 'solemn', 'grave', 'sober', 'earnest', 'sincere', 'frank',
    'rural', 'urban', 'civic', 'local', 'global', 'native', 'foreign', 'exotic', 'distant', 'remote', 'near',
    'close', 'far', 'inner', 'outer', 'golden', 'bronze', 'pewter', 'crystal', 'glassy', 'pearly', 'hazy',
    'cloudy', 'shady', 'sunlit', 'moonlit', 'starry', 'dusky', 'nightly', 'daily', 'weekly', 'yearly', 'hourly',
    'nippy', 'chilly', 'balmy', 'sultry', 'torrid', 'tropic', 'polar', 'arctic', 'alpine', 'coastal', 'marine',
    'tidal', 'fluvial', 'curly', 'wavy', 'straight', 'braided', 'knotted', 'tangled', 'tidy', 'neat', 'orderly',
    'messy', 'untidy', 'plain', 'fancy', 'ornate', 'simple', 'mighty', 'puny', 'feeble', 'frail', 'weak',
    'strong', 'potent', 'vigorous', 'lively', 'spirited', 'vital', 'animated', 'hushed', 'muted', 'serene',
    'placid', 'tranquil', 'peaceful', 'restful', 'sleepy', 'drowsy', 'dreamy', 'pensive', 'mindful', 'honest',
    'loyal', 'trusty', 'faithful', 'steady', 'constant', 'lasting', 'durable', 'eternal', 'endless', 'timeless',
    'ageless',
)

#: Минимумы канона (арх 005 «Случайность и коллизии»): 1024 существительных = 10 бит, 256 прилагательных = 8 бит.
MIN_NOUNS = 1024
MIN_ADJECTIVES = 256
#: Слова-префиксы видов — в словари не входят, чтобы первый сегмент не путался со словарным.
KIND_PREFIXES = frozenset(('msg', 'chunk', 'agent', 'tool', 'room', 'mod', 'evt'))
#: Предел длины слова по канону.
MAX_WORD_LENGTH = 8


def validate_words():
    """Инварианты словарей; нарушение — ошибка при импорте, а не битый id в рантайме."""
    for label, words, minimum in (('NOUNS', NOUNS, MIN_NOUNS), ('ADJECTIVES', ADJECTIVES, MIN_ADJECTIVES)):
        if len(words) < minimum:
            raise ValueError(f'словарь {label}: {len(words)} слов, минимум по канону 005 — {minimum}')
        if len(set(words)) != len(words):
            raise ValueError(f'словарь {label}: есть повторы')
        for word in words:
            if not (word.isascii() and word.isalpha() and word.islower() and len(word) <= MAX_WORD_LENGTH):
                raise ValueError(f'словарь {label}: слово {word!r} нарушает правила (строчная латиница, ≤ 8)')
            if word in KIND_PREFIXES:
                raise ValueError(f'словарь {label}: слово {word!r} совпадает с префиксом вида')
    if set(NOUNS) & set(ADJECTIVES):
        raise ValueError('прилагательные совпадают с существительными: ' + ', '.join(sorted(set(NOUNS) & set(ADJECTIVES))))


validate_words()
