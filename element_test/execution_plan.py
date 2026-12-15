"""Internal execution IR shared by single and batch assessment.

The graph selects declarations, never schedules business calls. Renderer consumes
source slices from this plan; teacher expectations are deliberately absent.
"""
from dataclasses import dataclass, field, asdict
from hashlib import sha256
import json
import re

from .indexer import mask_noncode, call_code, parse_module, method_call_expressions, method_local_callable_bindings
from .model import select_check_project
from .resolution import combined_library_symbols
from .yaml_io import InputError, InvalidTestError, RequiredBehaviorMismatch, UnsupportedSyntaxError


@dataclass(frozen=True)
class SymbolIdentity:
    provider: str
    project: str
    namespace: str
    owner: str
    declaration: str
    source_file: str
    version: str = ""

    def technical_name(self, prefix="ТестСимвол"):
        return prefix + sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()[:16]


@dataclass
class SourceSymbol:
    identity: SymbolIdentity
    owner: dict
    source: str
    parameter_types: list
    start: int
    end: int
    annotations: tuple = ()
    annotation_ranges: list = field(default_factory=list)
    local_structures: tuple = ()


@dataclass(frozen=True)
class CapabilityBinding:
    category: str
    operation: str
    owner: str
    adapter: str
    explanation: str
    source_file: str
    start: int
    end: int


class CapabilityRegistry:
    """Explicit native and metadata contracts, independent of business names."""
    native_owners = {"Консоль", "СериализацияJson", "Математика", "ДатаВремя", "Время",
                     "Дата", "Момент", "Ууид", "ЧасовойПояс", "Число", "Строка",
                     "Булево", "Тип", "Округление", "РежимОкругления"}
    native_functions = {"ТипЗнч"}
    native_methods = {
        "Размер", "Добавить", "ДобавитьВсе", "Удалить", "УдалитьВсе", "Очистить", "Получить",
        "Вставить", "ВставитьЕслиОтсутствует", "Содержит", "СодержитКлюч", "ПолучитьИлиУмолчание", "ПолучитьИлиНеопределено", "Ключи", "Значения",
        "Преобразовать", "Отфильтровать", "Отсортировать", "СоздатьКопию", "ВСтроку", "Представление",
        "Сократить", "СократитьСлева", "СократитьСправа", "Разделить", "Соединить",
        "Заменить", "Найти", "НачинаетсяС", "ЗаканчиваетсяНа", "Подстрока", "ВВерхнийРегистр",
        "ВНижнийРегистр", "ПолучитьТип", "ПолучитьОписание", "Форматировать", "Свернуть",
        "Любой", "Все", "Первый", "ПервыйИлиНеопределено", "Последний", "Индекс", "ИндексПервого", "Округлить", "Пусто", "Длина", "Единственный", "ПолноеСовпадение", "Сумма", "СортироватьПо", "УпорядочитьПо", "Отобрать", "ЕдинственныйИлиНеопределено", "ВСоответствие", "ВМассив", "Выполнить"}
    metadata_operations = {
        "Справочник": {"СоздатьОбъект", "ПолучитьСсылку", "ЗагрузитьОбъект", "Записать"},
        "Документ": {"СоздатьОбъект", "ПолучитьСсылку", "ЗагрузитьОбъект", "Записать"},
        "РегистрСведений": {"ДобавитьЗапись", "Записать", "Установить", "Прочитать"},
        "РегистрНакопления": {"ДобавитьЗапись", "Записать", "Установить", "Прочитать"},
    }

    def bind(self, operation, owner, *, project=False, callback=False, metadata=None,
             backend=False, source_file="", start=0, end=0):
        if project:
            category, adapter, why = "project", "original-source", "Разрешённая исходная декларация"
        elif callback:
            category, adapter, why = "callable", "native", "Вызов объявленного функционального параметра/лямбды"
        elif metadata:
            if operation not in self.metadata_operations.get(metadata["elementType"], set()):
                raise UnsupportedSyntaxError(f"Неподдержанная операция {owner}.{operation}")
            from .resolution import qualified
            owner = qualified(metadata)
            category = "metadata"
            adapter = "storage-session" if backend else "explicit-fixture"
            why = "Контракт вида " + metadata["elementType"]
        elif owner in self.native_owners or operation in self.native_functions or owner == "typed-native":
            category, adapter, why = "native", "executor-9.0", "Native обращение; компиляция проверяет сигнатуру"
        else:
            raise UnsupportedSyntaxError(f"Неразрешённый достижимый вызов {owner + chr(46) if owner else chr(32)}{operation}: {source_file}")
        return CapabilityBinding(category, operation, owner or "", adapter, why, source_file, start, end)


@dataclass
class ExecutionPlan:
    root: object
    model: dict
    check: dict
    module: dict
    original: str
    entry: SourceSymbol
    symbols: list
    aliases: dict
    rewrites: dict
    module_dependencies: dict
    bindings: list = field(default_factory=list)
    observations: dict = field(default_factory=dict)
    declarations: dict = field(default_factory=dict)
    unavailable: list = field(default_factory=list)
    storage_elements: list = field(default_factory=list)
    query_storage_elements: list = field(default_factory=list)
    sequence: list = field(default_factory=list)
    probes: list = field(default_factory=list)
    co_located_modules: dict = field(default_factory=dict)
    type_requirements: list = field(default_factory=list)
    contracts: object = None
    platform: object = None
    storage: object = None
    signature_types: list = field(default_factory=list)
    body_types: list = field(default_factory=list)
    module_type_dependencies: dict = field(default_factory=dict)
    source_transforms: dict = field(default_factory=dict)
    resources: list = field(default_factory=list)
    exception_types: set = field(default_factory=set)
    queries: list = field(default_factory=list)
    record_sets: list = field(default_factory=list)
    form: dict = field(default_factory=dict)
    openings: list = field(default_factory=list)
    open_forms: dict = field(default_factory=dict)
    constants: dict = field(default_factory=dict)
    clock: dict = field(default_factory=dict)
    executor_locale: str = None
    query_entry: dict = field(default_factory=dict)
    timers: dict = field(default_factory=dict)
    interface: dict = field(default_factory=dict)
    report: dict = field(default_factory=dict)
    navigation: dict = field(default_factory=dict)
    panel: dict = field(default_factory=dict)
    branches: list = field(default_factory=list)

    def to_dict(self):
        from .reference_codec import describe as describe_reference_codec
        lifecycle_contracts = self.storage.lifecycle_contracts if self.storage else []
        if self.storage and self.storage.config.get('lifecycle'):
            from .metadata_lifecycle import describe
            from .resolution import qualified
            elements = {qualified(e): e for e in self.model['elements']}
            lifecycle_contracts = [describe(elements[item['owner']], self.root)
                                   for item in lifecycle_contracts]
        return {"schemaVersion": 1, "executorProfile": self.check.get("runtimeProfile", self.model.get("compatibilityVersion", "9.0")),
                "sourceCompatibilityVersion": self.model.get("compatibilityVersion", "9.0"),
                "entry": asdict(self.entry.identity),
                "symbols": [{"identity": asdict(s.identity), "start": s.start, "end": s.end,
                             "source": s.source, "parameterTypes": s.parameter_types, "annotations": list(s.annotations),
                             "annotationRanges": s.annotation_ranges} for s in self.symbols],
                "dependencies": {k: sorted(v) for k, v in self.module_dependencies.items()},
                "coLocatedModules": self.co_located_modules,
                "bindings": [asdict(b) for b in self.bindings],
                "transforms": [{"sourceFile": path, "method": name, "spans": spans}
                               for (path, name), spans in self.rewrites.items()],
                "sourceTransforms": [{"sourceFile": path, "symbol": name, "spans": spans}
                                     for (path,name),spans in self.source_transforms.items() if spans],
                "resources": [asdict(r) for r in self.resources],
                "exceptionContracts": sorted(self.exception_types),
                "queries": self.queries,
                "queryEntry": self.query_entry,
                "recordSets": self.record_sets,
                "metadataLifecycle": lifecycle_contracts,
                "referenceCodec": describe_reference_codec(self.contracts),
                "metadataCompilation": getattr(self.contracts, 'storage_module_names', {}),
                "formContext": self.form, "formOpenings": self.openings, "openFormContexts": self.open_forms,
                "constants": self.constants, "clock": self.clock, "executorLocale": self.executor_locale,
                "timers": self.timers, "interface": self.interface,
                "report": self.report, "navigation": self.navigation, "panel": self.panel,
                "branches": self.branches,
                "observations": self.observations, "instanceProbes": self.probes, "declarations": self.declarations,
                "typeRequirements": self.type_requirements, "unavailable": self.unavailable}

    def to_json(self):
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n"


def validate_arguments(check, args, method, types, *, sequence=False):
    if not isinstance(args, list) or len(args) != len(types) and not check.get('_requiredTarget'):
        context = ' sequence' if sequence else ''
        raise InvalidTestError(f'Количество аргументов{context} не совпадает с сигнатурой')
    if not check.get('_requiredTarget'):
        return
    problem = None
    if len(args) != len(types):
        problem = f'Ожидаемая сигнатура предполагает другое число параметров ({len(args)}).'
    else:
        scalar_types = {'Строка': (str,), 'Булево': (bool,), 'Число': (int, float)}
        references = ({'contextPath'}, {'actionArg'}, {'actionResult'})
        for index, (value, typ) in enumerate(zip(args, types), 1):
            base = typ.removesuffix('?')
            if base not in scalar_types or value is None and typ.endswith('?'):
                continue
            if isinstance(value, dict) and set(value) in references:
                continue
            if base == 'Число' and isinstance(value, dict) and set(value) == {'decimal'}:
                continue
            if type(value) not in scalar_types[base]:
                problem = f'Аргумент {index} из критерия несовместим с параметром типа «{typ}».'
                break
    if problem is None:
        return
    declaration = parse_module(method)[0][0]
    parameters = ', '.join(p.strip() for p in declaration.parameters(method))
    result = declaration.return_type(method)
    signature = f'{declaration.name}({parameters})' + (f': {result}' if result else '')
    raise RequiredBehaviorMismatch(f'{problem} В проекте объявлено «{signature}».')


def plan_execution(root, source_model, check):
    if 'generative' in check:
        from .generative import planning_check
        check = planning_check(check)
    entries = {'report', 'navigation', 'panel', 'interface', 'querySource', 'formRequirement'} & check.keys()
    if 'branches' in check and type(check['branches']) is not bool:
        raise InvalidTestError('branches требует Булево')
    if entries and check.get('branches'):
        raise InvalidTestError('branches требует исходный method entry; декларативные поверхности имеют отдельные знаменатели')
    if len(entries) > 1:
        raise InvalidTestError('runtime требует один декларативный вход')
    if entries & {'report', 'navigation', 'panel'}:
        from .report_runtime import plan_surface
        return plan_surface(root, source_model, check)
    if 'interface' in check:
        from .interface_runtime import plan_interface
        return plan_interface(root, source_model, check)
    if 'querySource' in check:
        from .source_query import plan_source_query
        return plan_source_query(root, source_model, check)
    if 'formRequirement' in check:
        from .declarative_bindings import plan_binding
        return plan_binding(root, source_model, check)
    from .runtime import extract_method, project_method_closure
    root, selected = select_check_project(root, source_model, check)
    if 'storage' in check and not isinstance(check['storage'], dict):
        raise InvalidTestError('storage должен быть объектом')
    if 'mocks' in check and not isinstance(check['mocks'], dict):
        raise InvalidTestError('mocks должен быть объектом')
    target = check.get("target", {})
    if not isinstance(target, dict) or not isinstance(target.get("method"), str):
        raise InvalidTestError("target требует module и method")
    modules = [m for m in selected["modules"] if m["name"] == target.get("module")
               and ("namespace" not in target or m["namespace"] == target["namespace"])]
    if len(modules) != 1:
        raise InvalidTestError("Целевой модуль отсутствует или неоднозначен")
    module = modules[0]
    original = (root / module["sourceFile"]).read_text(encoding="utf-8-sig")
    from .form_context import form_declaration
    if "context" in check and ((module.get("moduleType") != "object" and not form_declaration(selected, module)) or not isinstance(check["context"], dict)):
        raise InvalidTestError("context допустим только как объект для модуля Объект")
    from .form_effects import contract, lifecycle_roots
    effect_contract = contract(check, selected, module)
    method, types = extract_method(original, target["method"], allow_void=True)
    if "context" in check and form_declaration(selected, module) and effect_contract is None:
        from .indexer import method_local_bindings, method_binding_visible
        selected_node = parse_module(method)[0][0]
        local_bindings = method_local_bindings(method, selected_node)
        own_methods = {n.name for n in parse_module(original)[0]}
        for form_call in method_call_expressions(method, selected_node):
            receiver = form_call.receiver
            shadowed = receiver and method_binding_visible(local_bindings, receiver.split('.')[0], form_call.receiver_start or form_call.start)
            if shadowed:
                continue
            write_effect = (form_call.name == 'Записать' and receiver in {'этот', 'Объект', 'этот.Объект'}
                            or form_call.name == 'Записать' and receiver is None and 'Записать' not in own_methods)
            open_effect = (form_call.name == 'Открыть' and any(
                e['name'] == receiver and e['elementType'] == 'КомпонентИнтерфейса' for e in selected['elements']))
            if write_effect or open_effect:
                if check.get('_requiredTarget'):
                    raise RequiredBehaviorMismatch(f'Неверное поведение «{target["method"]}». '
                                                   f'Критерий не допускает вызов «{form_call.name}».')
                raise UnsupportedSyntaxError('Эффект формы ' + form_call.name + ' вне контракта №34')
    if "context" not in check and re.search(r"\bэтот\b", call_code(method)):
        raise InvalidTestError("Для объектного метода требуется context с начальными полями")
    validate_arguments(check, check.get('args', []), method, types)
    runtime_model = combined_library_symbols(root, selected, source_model)
    reachable, aliases, rewrites, dependencies = project_method_closure(root, runtime_model, module, target["method"])
    sequence = check.get('sequence')
    if sequence is not None:
        if not isinstance(sequence, list) or not sequence or len(sequence) > 40:
            raise InvalidTestError('sequence требует 1..40 вызовов/действий сессии')
        all_reachable = {(o['sourceFile'], parse_module(t)[0][0].name): (o,t,p) for o,t,p in reachable}
        from .timer_events import validate_step
        for step in sequence:
            if check.get('_interface') and isinstance(step, dict) and len(step) == 1 and 'method' not in step:
                continue
            if validate_step(step, check):
                continue
            if not isinstance(step, dict) or set(step) != {'method', 'args'} or not isinstance(step['args'], list):
                raise InvalidTestError('sequence вызов требует method и args')
            step_method, step_types = extract_method(original, step['method'], allow_void=True)
            validate_arguments(check, step['args'], step_method, step_types, sequence=True)
            more, step_aliases, step_rewrites, step_deps = project_method_closure(root, runtime_model, module, step['method'])
            aliases.update(step_aliases)
            rewrites.update(step_rewrites)
            for path, deps in step_deps.items():
                dependencies.setdefault(path, set()).update(deps)
            for owner, text, params in more:
                all_reachable[(owner['sourceFile'], parse_module(text)[0][0].name)] = (owner,text,params)
        reachable = list(all_reachable.values())
    for lifecycle_module, lifecycle_method in lifecycle_roots(root, runtime_model, effect_contract):
        more, a, w, deps = project_method_closure(root, runtime_model, lifecycle_module, lifecycle_method)
        aliases.update(a); rewrites.update(w)
        for path, values in deps.items():
            dependencies.setdefault(path, set()).update(values)
        existing = {(o['sourceFile'], parse_module(t)[0][0].name) for o,t,_ in reachable}
        reachable.extend((o,t,p) for o,t,p in more if (o['sourceFile'],parse_module(t)[0][0].name) not in existing)
    # Contract handlers are additional roots; their bodies remain original declarations.
    if 'storage' in check:
        from .generated_types import ProjectTypes
        from .runtime import constructor_types, body_type_references
        pending = list(reachable)
        handler_sources = {m['sourceFile']: (root / m['sourceFile']).read_text(encoding='utf-8-sig')
                           for m in runtime_model['modules']}
        handler_declarations = {p: parse_module(s)[0] for p, s in handler_sources.items()}
        seen_methods = {(o['sourceFile'], parse_module(t)[0][0].name) for o,t,_ in reachable}
        visited_owners = set()
        while pending:
            owner, text, parameters = pending.pop()
            c = ProjectTypes(runtime_model, owner['namespace'], owner.get('imports', []))
            node = parse_module(text)[0][0]
            # Merely reading or passing a reference does not make its write
            # handlers reachable. Teacher seeds bypass source handlers as well.
            from .call_types import infer_receiver_type
            from .indexer import method_local_bindings
            locals_ = method_local_bindings(text, node)
            requirement_types = []
            if check.get('_interface') and check.get('formEffects', {}).get('write') and owner['sourceFile'] == module['sourceFile']:
                from .form_context import describe_form
                obj_type = describe_form(form_declaration(runtime_model, module), extended=True)['objectType']
                if obj_type:
                    requirement_types.append(obj_type)
            for call in method_call_expressions(text, node):
                if call.name != 'Записать':
                    continue
                typ = infer_receiver_type(text, node, call, owner, runtime_model,
                                          handler_declarations, handler_sources, locals_)
                if typ and typ.rstrip('?').endswith(('.Объект', '.НаборЗаписей')):
                    requirement_types.append(typ)
                elif effect_contract and owner['sourceFile'] == module['sourceFile'] and call.receiver in {None, 'этот'} and not any(n.name == 'Записать' for n in handler_declarations[owner['sourceFile']]):
                    element = form_declaration(runtime_model, module)
                    from .form_context import describe_form
                    requirement_types.append(describe_form(element)['objectType'])
                elif call.receiver in {None, 'этот'} and owner['name'].endswith(('.Объект', '.НаборЗаписей')):
                    requirement_types.append(owner['name'])
            for requirement in requirement_types:
                for type_owner, variant in re.findall(r"([^\s<>,|?]+)\.(Объект|Данные|НаборЗаписей)", requirement):
                    matches = c.resolve(type_owner)
                    if len(matches) != 1:
                        continue
                    element = matches[0]
                    variant = 'НаборЗаписей' if variant == 'НаборЗаписей' else 'Объект'
                    identity = (element['namespace'], element['name'], variant)
                    if identity in visited_owners:
                        continue
                    visited_owners.add(identity)
                    object_modules = [m for m in runtime_model['modules'] if m['namespace'] == element['namespace']
                                      and m['name'] == element['name'] + '.' + variant]
                    if len(object_modules) != 1:
                        continue
                    objmod = object_modules[0]
                    source = (root / objmod['sourceFile']).read_text(encoding='utf-8-sig')
                    names = {n.name for n in parse_module(source)[0]}
                    for handler in sorted(names & {'ПередЗаписью', 'ПослеЗаписи'}):
                        more, more_aliases, more_rewrites, more_deps = project_method_closure(root, runtime_model, objmod, handler)
                        aliases.update(more_aliases)
                        rewrites.update(more_rewrites)
                        for path, deps in more_deps.items():
                            dependencies.setdefault(path, set()).update(deps)
                        for o,t,p in more:
                            key = o['sourceFile'], parse_module(t)[0][0].name
                            if key not in seen_methods:
                                seen_methods.add(key)
                                reachable.append((o,t,p))
                                pending.append((o,t,p))
    symbols = []
    original_nodes = {}
    for owner, text, parameters in reachable:
        node = parse_module(text)[0][0]
        path = owner['sourceFile']
        if path not in original_nodes:
            source = (root / path).read_text(encoding="utf-8-sig")
            original_nodes[path] = {n.name: n for n in parse_module(source)[0]}
        absolute = original_nodes[path][node.name]
        props = runtime_model.get("properties", {})
        library = next((item for item in source_model.get('libraries', [])
                        if owner.get('_libraryPrefix') == item['provider'] + '::' + item['name']), None)
        provider = library['provider'] if library else str(props.get('Поставщик', ''))
        project_name = library['name'] if library else str(props.get('Имя', ''))
        version = library['version'] if library else str(props.get('Версия') or '')
        identity = SymbolIdentity(provider, project_name, owner['namespace'], owner['name'], node.name,
                                  owner['sourceFile'], version)
        annotation_contract = {'Глобально', 'ВПроекте', 'ВПодсистеме', 'Локально', 'Обработчик',
                               'НаСервере', 'НаКлиенте', 'ДоступноСКлиента', 'ИменованныеПараметры'}
        unsupported = set(absolute.annotations) - annotation_contract
        if unsupported:
            from .yaml_io import InputError
            raise InputError('Неподдержанная аннотация достижимого метода: ' + ', '.join(sorted(unsupported)))
        complete_source = (root / path).read_text(encoding='utf-8-sig')
        prefix = complete_source[:absolute.start]
        attached = re.search(r'(?:@[\w]+[^\n]*\n\s*)+$', prefix)
        annotation_ranges = [{'name': m[1], 'start': attached.start() + m.start(),
                              'end': attached.start() + m.end()}
                             for m in re.finditer(r'@(\w+)', attached[0])] if attached else []
        symbols.append(SourceSymbol(identity, owner, text, parameters, absolute.start, absolute.end,
                                    tuple(absolute.annotations), annotation_ranges))
    plan = ExecutionPlan(root, runtime_model, check, module, original, symbols[0], symbols,
                         aliases, rewrites, dependencies,
                         observations={k: check[k] for k in ("observe", "captureCalls", "captureException", "observeFailure", "trace", "snapshotArgs", "snapshotConstants") if k in check})
    if sequence:
        plan.sequence = sequence
    if not isinstance(check.get('trace', False), bool):
        raise InvalidTestError('trace должен быть Булево')
    from .branches import prepare as prepare_branches
    prepare_branches(plan)
    if 'storage' in check:
        from .generated_types import ProjectTypes
        from .runtime import constructor_types, body_type_references
        c = ProjectTypes(runtime_model, module['namespace'], module.get('imports', []))
        requested = []
        for symbol in symbols:
            c.namespace, c.imports = symbol.owner['namespace'], symbol.owner.get('imports', [])
            node = parse_module(symbol.source)[0][0]
            tokens = list(symbol.parameter_types) + [node.return_type(symbol.source) or '']
            tokens += [t for _, _, t in constructor_types(symbol.source) + body_type_references(symbol.source)]
            # Identity-only references do not require their owner's complete
            # object schema. Actual loads/writes bind it below.
            for token in tokens:
                for owner in re.findall(r"([^\s<>,|?]+)\.(?:Объект|Данные)", token):
                    for element in c.resolve(owner):
                        if element['elementType'] in {'Справочник', 'Документ'} and element not in requested:
                            requested.append(element)
        plan.storage_elements = requested
    from .declarations import declaration_closure
    plan.declarations = declaration_closure(root, runtime_model, reachable, aliases, rewrites, dependencies)
    from .source_contracts import bind_source_contracts, bind_system_ids
    from .form_context import prepare_form, bind_form_call
    prepare_form(plan)
    from .form_context import describe_form
    from .resolution import qualified
    plan.open_forms = {qualified(e): describe_form(e) for e in runtime_model['elements']
                       if qualified(e) in (effect_contract or {}).get('lifecycle', {})}
    from .session_contracts import prepare_session, bind_session_call
    prepare_session(plan)
    from .timer_events import prepare_timers, bind_timer_call
    prepare_timers(plan)
    bind_source_contracts(plan)
    registry = CapabilityRegistry()
    reachable_names = {s.identity.declaration for s in symbols}
    source_cache = {path: (root / path).read_text(encoding='utf-8-sig')
                    for path in dict.fromkeys(s.owner['sourceFile'] for s in symbols)}
    declaration_cache = {path: parse_module(source)[0] for path,source in source_cache.items()}
    from .local_structures import scalar_structures
    for symbol in symbols:
        symbol.local_structures = tuple(scalar_structures(source_cache[symbol.identity.source_file]))
    for symbol in symbols:
        node = parse_module(symbol.source)[0][0]
        callable_bindings = method_local_callable_bindings(symbol.source, node)
        for call in method_call_expressions(symbol.source, node):
            if call.name is None:
                continue  # project closure rejects unproved dynamic destinations
            form_binding = bind_form_call(plan, symbol, node, call)
            if form_binding:
                plan.bindings.append(form_binding)
                continue
            owner = call.receiver
            from .resolution import resolve_call_modules
            from .indexer import method_local_bindings, method_callable_binding_visible
            from .call_types import infer_receiver_type, receiver_object_modules
            bindings = method_local_bindings(symbol.source, node)
            inferred = infer_receiver_type(symbol.source, node, call, symbol.owner, runtime_model,
                                           declaration_cache, source_cache, bindings)
            destinations = receiver_object_modules(inferred, symbol.owner, runtime_model)
            if owner and not destinations:
                destinations = resolve_call_modules(runtime_model['modules'], owner, symbol.owner['namespace'],
                                                    symbol.owner.get('imports', []), runtime_model.get('properties'))
            project = (((owner is None and call.receiver_start is None or owner == 'этот') and call.name in
                        {s.identity.declaration for s in symbols if s.identity.source_file == symbol.identity.source_file})
                       or any(s.owner['sourceFile'] == dest['sourceFile'] and s.identity.declaration == call.name
                              for dest in destinations for s in symbols))
            callback = owner is None and method_callable_binding_visible(callable_bindings, call.name, call.start)
            timer_binding = bind_timer_call(plan, symbol, node, call, project=project, callback=callback)
            if timer_binding:
                plan.bindings.append(timer_binding)
                continue
            session_binding = bind_session_call(plan, symbol, node, call, project=project)
            if session_binding:
                plan.bindings.append(session_binding)
                continue
            if not project and owner in {'Транзакции', 'Стд::БазаДанных::Транзакции'}:
                continue  # Bound to verified resource/API spans by bind_source_contracts.
            receiver = owner
            if not project and call.receiver_start is not None and (inferred or call.name in registry.native_methods):
                receiver = 'typed-native'
            metadata = None
            if not project and owner and call.name in {'ПолучитьСсылку', 'СоздатьОбъект'}:
                from .generated_types import ProjectTypes
                lookup = ProjectTypes(runtime_model, symbol.owner['namespace'], symbol.owner.get('imports', []))
                candidates = lookup.resolve(owner)
                if len(candidates) == 1 and candidates[0]['elementType'] in {'Справочник', 'Документ'}:
                    if 'storage' not in check:
                        from .yaml_io import InputError
                        raise InputError('Операция менеджера требует storage')
                    metadata = candidates[0]
                    if metadata not in plan.storage_elements:
                        plan.storage_elements.append(metadata)
            if inferred and call.name in {'ЗагрузитьОбъект', 'Записать', 'Установить', 'ДобавитьЗапись', 'Прочитать'}:
                from .generated_types import ProjectTypes
                c = ProjectTypes(runtime_model, symbol.owner['namespace'], symbol.owner.get('imports', []))
                matches = c.resolve(inferred.rstrip('?').partition('.')[0])
                if len(matches) == 1 and matches[0]['elementType'] in {'РегистрСведений', 'РегистрНакопления'}:
                    metadata = matches[0]
                    allowed = check.get('mocks', {}).get('registers', []) + check.get('storage', {}).get('registers', [])
                    from .resolution import qualified
                    if matches[0]['name'] not in allowed and qualified(matches[0]) not in allowed:
                        from .yaml_io import InputError
                        raise InputError('Операция регистра требует явный контракт')
                if len(matches) == 1 and matches[0]['elementType'] in {'Справочник', 'Документ'}:
                    metadata = matches[0]
                    if 'storage' not in check and not (call.name == 'ЗагрузитьОбъект' and check.get('mocks', {}).get('objects')):
                        from .yaml_io import InputError
                        raise InputError('Операция объекта требует явный storage контракт')
                    if not project and 'storage' in check and metadata not in plan.storage_elements:
                        plan.storage_elements.append(metadata)
            if call.name in {'ПолучитьСсылку', 'СоздатьОбъект'} and owner is None:
                matches = [e for e in runtime_model['elements'] if e['name'] == symbol.owner['name']
                           and e['namespace'] == symbol.owner['namespace']]
                if len(matches) == 1 and matches[0]['elementType'] in {'Справочник', 'Документ'}:
                    if 'storage' not in check:
                        from .yaml_io import InputError
                        raise InputError('Операция менеджера с Ууид/хранением требует явный storage контракт')
                    metadata = matches[0]
            from .query_api import proven_api_call
            if not project and proven_api_call(symbol, runtime_model, call):
                plan.bindings.append(CapabilityBinding('query-api',call.name,owner,'typed-receiver-044',
                    'Получатель разрешён по исходному объявлению запроса/результата',symbol.identity.source_file,
                    symbol.start+call.start,symbol.start+call.end))
                continue
            plan.bindings.append(registry.bind(call.name, receiver, project=project, callback=callback, metadata=metadata, backend="storage" in check,
                                  source_file=symbol.identity.source_file,
                                  start=symbol.start + call.start, end=symbol.start + call.end))
    bind_types(plan)
    from .instance_probes import prepare_probes
    try:
        prepare_probes(plan)
    except InvalidTestError as exc:
        raise InvalidTestError(f'{exc} ({plan.entry.identity.source_file}:{plan.entry.start}-{plan.entry.end})') from exc
    from .storage_queries import bind_queries
    bind_queries(plan)
    from .query_api import bind_dynamic
    bind_dynamic(plan)
    from .record_sets import bind_record_sets
    bind_record_sets(plan)
    bind_system_ids(plan)
    return plan


def bind_types(plan):
    """Close and validate declarations before renderer writes any source files."""
    from .generated_types import ProjectTypes
    from .local_structures import scalar_structures
    from .platform_mocks import PlatformMocks
    from .runtime import constructor_types, body_type_references, _project_body_type, RUNTIME_CONSTRUCTORS
    c = ProjectTypes(plan.model, plan.module['namespace'], plan.module.get('imports', []))
    c.declarative_read = plan.check.get('_declarativeBindings', False)
    c.query_slice_clock = plan.clock
    if plan.form:
        c.reference_id_type = 'Ууид'
    c.rename_collisions = True
    c.inline_locals = 'context' not in plan.check
    c.local_source = c.current_source = plan.module['sourceFile']
    c.local_structures = scalar_structures(plan.original)
    c.local_by_source = {path: scalar_structures((plan.root / path).read_text(encoding='utf-8-sig'))
                         for path in dict.fromkeys(s.owner['sourceFile'] for s in plan.symbols)}
    from .source_contracts import EXCEPTION_OWNER
    c.platform_type_aliases = {typ: EXCEPTION_OWNER + '.' + typ for typ in plan.exception_types}
    for typ, canonical in list(c.platform_type_aliases.items()):
        c.definitions[canonical] = '@Глобально\nисключение ' + typ + '\n;\n'
        c.platform_type_aliases['Стд::' + typ] = canonical
    if plan.form:
        if plan.form.get('extended'):
            from .interface_runtime import prepare_ui_aliases
            prepare_ui_aliases(plan, c)
        for symbol in plan.symbols:
            c.namespace, c.imports = symbol.owner['namespace'], symbol.owner.get('imports', [])
            for typ in symbol.parameter_types:
                if typ in {'ОбычнаяКоманда', 'Кнопка', 'СобытиеПриНажатии'} or re.fullmatch(r'КомандаСПараметром<.+>', typ):
                    if c.resolve(typ.split('<')[0]):
                        raise UnsupportedSyntaxError('Конфликт проектного и системного типа команды')
                    if '<' in typ:
                        c.require(typ[len('КомандаСПараметром<'):-1])
                    alias = 'ТестКоманда' + sha256(typ.encode()).hexdigest()[:16] + '.Значение'
                    c.platform_type_aliases[typ] = alias
                    c.definitions[alias] = '@Глобально\nструктура Значение\n;\n'
                    c.fields[alias] = []
    from .query_context import prepare_query_context
    prepare_query_context(plan, c)
    from .query_access import prepare_query_access
    prepare_query_access(plan, c)
    mocks = plan.check.get('mocks', {})
    if set(mocks) - {'objects', 'registers', 'queries'}:
        raise InvalidTestError('Поддерживаются mocks.objects, mocks.registers, mocks.queries')
    if 'storage' in plan.check:
        from .storage import MetadataStorage
        if mocks:
            raise InvalidTestError('storage и mocks требуют разных сценариев')
        plan.storage = MetadataStorage(c, plan.check['storage'],
            audit_history='formEffects' in plan.check or plan.check.get('_interfaceLifecycleAudit', False))
    from .query_api import prepare_query_types, dynamic_queries
    prepare_query_types(plan, c)
    c.configure_references(mocks.get('objects', {}))
    plan.platform = PlatformMocks(c, mocks, plan.check)
    plan.platform.storage_mode = plan.storage is not None
    for symbol in plan.symbols:
        c.current_source = symbol.owner['sourceFile']
        c.namespace, c.imports = symbol.owner['namespace'], symbol.owner.get('imports', [])
        node = parse_module(symbol.source)[0][0]
        types = symbol.parameter_types + ([node.return_type(symbol.source)] if node.return_type(symbol.source) not in {None,'ничто'} else [])
        plan.signature_types.extend(types)
        dynamic_spans = list(dynamic_queries(symbol.source, plan.model, symbol.owner, symbol.local_structures))
        body = [t for a,_,t in constructor_types(symbol.source) if t not in RUNTIME_CONSTRUCTORS
                and not any(d.start <= a < d.end for d in dynamic_spans)]
        if any((c.current_source,t) in getattr(c,'produced_types',{}) for _,_,t in constructor_types(symbol.source)):
            raise UnsupportedSyntaxError('Порождённый тип не имеет публичного конструктора')
        if any(c.canonical_type(t) in set(c.produced_types.values()) for _,_,t in constructor_types(symbol.source)):
            raise UnsupportedSyntaxError('Порождённый тип не имеет публичного конструктора')
        body += [t for _,_,t in body_type_references(symbol.source) if _project_body_type(c,t)]
        plan.body_types.extend(body)
        for typ in types + body:
            try:
                c.require(typ)
            except InputError as exc:
                raise type(exc)(f'{exc} ({symbol.identity.source_file}:{symbol.start}-{symbol.end})') from exc
            canonical = c.sbsl_type(typ)
            plan.module_type_dependencies.setdefault(symbol.owner['sourceFile'], []).append(canonical)
            plan.type_requirements.append({'type': typ, 'canonical': canonical,
                'sourceFile': symbol.owner['sourceFile'], 'symbol': symbol.identity.declaration})
    # Field dependencies are generated recursively from metadata, never from business names.
    c.namespace, c.imports = plan.module['namespace'], plan.module.get('imports', [])
    from .form_context import generate_form_types
    generate_form_types(plan, c)
    plan.contracts = c
    if plan.storage and plan.storage.config.get('lifecycle'):
        from .metadata_lifecycle import describe, object_validation
        from .resolution import qualified
        for element in plan.storage_elements:
            owner = c.canonical_type(qualified(element))
            for variant in ('Объект', 'Данные'):
                c.require(owner + '.' + variant)
            object_validation(plan.storage, element, owner, 'Ссылка.Идентификатор.ВСтроку()' if c.reference_id_type == 'Ууид' else 'Ссылка.Идентификатор')
            plan.storage.lifecycle_contracts.append(describe(element, plan.root))
    # Script forbids A.Object -> A's source manager -> A.Object imports.
    # Co-locate that original static manager with its generated metadata types.
    if plan.module.get('moduleType') == 'object' and 'context' in plan.check:
        owner = plan.module['name'].removesuffix('.Объект')
        canonical = c.canonical_type(owner)
        for symbol in plan.symbols:
            source = symbol.owner
            if source['name'] == owner and source['namespace'] == plan.module['namespace']:
                path = source['sourceFile']
                old_alias = plan.aliases[path]
                plan.co_located_modules[path] = canonical
                plan.aliases[path] = canonical
                for key, spans in plan.rewrites.items():
                    plan.rewrites[key] = [(a,b,canonical if value == old_alias else value) for a,b,value in spans]
    from .form_effects import generate_effects
    generate_effects(plan, c)
    from .session_contracts import generate_session_types
    generate_session_types(plan, c)
    for typ,fields in c.fields.items():
        for f in fields:
            plan.type_requirements.append({'owner': typ, 'field': f['Имя'], 'type': f['Тип']})
    plan.contracts = c
