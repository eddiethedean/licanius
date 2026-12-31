//! Compile bounded, resolved version 1 declarations into the native Arrow plan.
use std::{
    collections::{HashMap, HashSet},
    sync::Arc,
};

use licanius_core::{
    ArrowStorage, CompiledSchema, FieldSpec, PrimitiveType, ScalarRuleDeclaration, dataset,
    exact::{ExactKind, ExactRules},
    nested::{Field, ListLayout, NestedSchema, Node, UnionLayout},
    predicate,
};
use serde_json::Value;

use crate::{
    ContractLimits,
    declaration::{self, Object, array, flag, integer, keys, narrow, object, tag, text, wrapped},
    error::{Result, fail, schema},
    json::Budget,
};

pub struct Contract {
    pub model_name: String,
    pub artifact: Vec<u8>,
    pub schema: CompiledSchema,
    pub nested: Option<NestedSchema>,
    pub bindings: Bindings,
    pub physical_names: Vec<String>,
    pub direct_table: bool,
    pub ipc_only: Option<Unsupported>,
    pub ambiguous: Option<Unsupported>,
    pub unsupported: Option<Unsupported>,
    pub text_unsupported: Option<Unsupported>,
    pub output_unsupported: Option<Unsupported>,
    pub table_unsupported: Option<Unsupported>,
    pub host: HostPlan,
}

pub struct HostPlan {
    pub record_unsupported: Option<Unsupported>,
    pub json_unsupported: Option<Unsupported>,
    pub embedded: Option<Unsupported>,
    pub trusted: Option<String>,
    pub tree: Arc<Node>,
    pub names: Vec<String>,
    pub nested_bindings: HashMap<usize, Bindings>,
    pub unsupported: Option<Unsupported>,
}

pub struct Unsupported {
    pub feature: &'static str,
    pub path: Vec<String>,
}

pub struct Bindings {
    pub fields: Vec<FieldBinding>,
    pub aliases: HashMap<String, NameBinding>,
    pub ignore_extras: bool,
}

pub struct FieldBinding {
    pub embedded: bool,
    pub name: String,
    pub primary: String,
    pub plain_json_key: bool,
}

#[derive(Clone, Copy)]
pub enum NameBinding {
    Active(usize),
    Forbidden(usize),
    Ignore,
    Extra,
}

struct Builder<'a, 'b> {
    budget: &'a mut Budget<'b>,
    decoded_bytes: usize,
    fields: Vec<FieldSpec>,
    storage: Vec<ArrowStorage>,
    scalar: Vec<Option<ScalarRuleDeclaration>>,
    exact: Vec<Option<Box<ExactRules>>>,
    names: Vec<String>,
    physical_names: Vec<String>,
    nested: bool,
    embedded: Option<Unsupported>,
    inside_embedded: bool,
    extension_depth: usize,
    direct_table: bool,
    ipc_only: Option<Unsupported>,
    ambiguous: Option<Unsupported>,
    unsupported: Option<Unsupported>,
    text_unsupported: Option<Unsupported>,
    output_unsupported: Option<Unsupported>,
    table_unsupported: Option<Unsupported>,
    host_bindings: HashMap<usize, Bindings>,
    record_unsupported: Option<Unsupported>,
    json_unsupported: Option<Unsupported>,
}

// Version and family checks run before the full member lists are validated.
fn required<'a>(entry: &'a Object, key: &str) -> Result<&'a Value> {
    entry
        .get(key)
        .ok_or_else(|| schema("missing required contract member"))
}

pub fn load(input: &[u8], limits: &ContractLimits) -> Result<Contract> {
    let mut budget = Budget::new(limits);
    let mut parsed = budget.parse(input)?;
    let envelope = object(&parsed)?;
    if required(envelope, "version")?.as_u64() != Some(1) {
        return Err(fail(
            "unsupported_contract_version",
            "unsupported portable contract version",
        ));
    }
    keys(
        envelope,
        &[
            "format",
            "version",
            "model_name",
            "family",
            "root",
            "predicates",
            "dataset_rules",
        ],
        &[],
    )?;
    if text(&envelope["format"])? != "licanius" {
        return Err(schema("invalid portable contract format"));
    }
    budget.check_metadata(&parsed)?;

    let root_family = family(&envelope["family"])?.to_owned();
    let root = object(&envelope["root"])?;
    if tag(root)? != "struct" {
        return Err(schema("contract root must be a struct"));
    }
    canonicalize_families(&mut parsed["root"], &root_family, false, 1, false)?;
    let envelope = object(&parsed)?;
    let model_name = text(&envelope["model_name"])?;
    let root = object(&envelope["root"])?;
    let active = required(root, "fields")?;
    let nested = array(active)?.iter().any(|field| {
        if field["rules"].as_array().is_some_and(|rules| {
            rules.iter().any(|r| match r["kind"].as_str() {
                Some("encoding_chain") => true,
                Some("dictionary" | "run_end") => !matches!(
                    field["type"]["kind"].as_str(),
                    Some(
                        "int8"
                            | "uint8"
                            | "int16"
                            | "uint16"
                            | "int32"
                            | "uint32"
                            | "int64"
                            | "uint64"
                            | "bool"
                            | "float32"
                            | "float64"
                    )
                ),
                _ => false,
            })
        }) {
            return true;
        }
        matches!(
            field["type"]["kind"].as_str(),
            Some(
                "list"
                    | "extension"
                    | "struct"
                    | "largelist"
                    | "fixedsizelist"
                    | "listview"
                    | "largelistview"
                    | "map"
                    | "denseunion"
                    | "sparseunion"
            )
        )
    });
    let mut builder = Builder {
        decoded_bytes: budget.workspace,
        budget: &mut budget,
        fields: Vec::new(),
        storage: Vec::new(),
        scalar: Vec::new(),
        exact: Vec::new(),
        names: Vec::new(),
        physical_names: Vec::new(),
        nested,
        embedded: None,
        inside_embedded: false,
        extension_depth: 0,
        direct_table: false,
        ipc_only: None,
        ambiguous: None,
        unsupported: None,
        text_unsupported: None,
        output_unsupported: None,
        table_unsupported: None,
        host_bindings: HashMap::new(),
        record_unsupported: None,
        json_unsupported: None,
    };
    let (tree, bindings) = builder.structure(root, 1, &mut Vec::new(), true, true)?;
    let trusted = if tree.has_collections() || builder.exact.iter().any(Option::is_some) {
        None
    } else {
        crate::trusted::project(
            builder.budget,
            &tree,
            &bindings,
            &builder.host_bindings,
            &builder.fields,
            &builder.scalar,
        )
    };
    let mut compiled =
        CompiledSchema::with_scalar_rules(builder.fields, builder.storage, builder.scalar)
            .map_err(|_| schema("invalid or conflicting portable scalar rules"))?;
    if builder.exact.iter().any(Option::is_some) {
        compiled = compiled
            .with_exact_rules(builder.exact)
            .map_err(|_| schema("invalid exact rule plan"))?;
    }
    let nested = nested
        .then(|| NestedSchema::new(Arc::clone(&tree), builder.names.clone(), &compiled))
        .transpose()
        .map_err(|_| schema("invalid nested schema"))?;

    let predicates = predicates(&envelope["predicates"])?;
    if !predicates.is_empty() {
        let plan = predicate::Plan::compile(&compiled, nested.as_ref(), predicates)
            .map_err(|_| schema("invalid portable predicate declarations"))?;
        compiled.set_predicates(plan);
    }
    let dataset = dataset_rules(&envelope["dataset_rules"])?;
    if !dataset.is_empty() {
        let plan = dataset::Plan::compile(&compiled, nested.as_ref(), dataset)
            .map_err(|_| schema("invalid portable dataset declarations"))?;
        compiled.set_dataset(plan);
    }
    let host = HostPlan {
        trusted: if builder.embedded.is_none() && compiled.predicates().is_none() {
            trusted
        } else {
            None
        },
        embedded: builder.embedded,
        tree,
        names: builder.names,
        nested_bindings: builder.host_bindings,
        record_unsupported: builder.record_unsupported,
        json_unsupported: builder.json_unsupported,
        unsupported: compiled.dataset().is_some().then(|| Unsupported {
            feature: "record_predicates_or_dataset_rules",
            path: Vec::new(),
        }),
    };
    // Retain only the canonical UTF-8 artifact, independent of the caller's
    // buffer. The v1 envelope has fixed ASCII keys and sorted object maps.
    let artifact = serde_json::to_vec(&parsed).map_err(|_| schema("contract encoding failed"))?;
    if artifact.len() > limits.artifact {
        return Err(crate::error::limit("maxArtifactBytes", limits.artifact));
    }
    Ok(Contract {
        artifact,
        model_name: model_name.to_owned(),
        schema: compiled,
        nested,
        bindings,
        physical_names: builder.physical_names,
        direct_table: builder.direct_table || builder.ipc_only.is_some(),
        ipc_only: builder.ipc_only,
        ambiguous: builder.ambiguous,
        unsupported: builder.unsupported,
        text_unsupported: builder.text_unsupported,
        output_unsupported: builder.output_unsupported,
        table_unsupported: builder.table_unsupported,
        host,
    })
}

fn family(value: &Value) -> Result<&str> {
    let family = text(value)?;
    if !matches!(family, "base" | "records" | "columns" | "json" | "arrow") {
        return Err(schema("unknown portable model family"));
    }
    Ok(family)
}

// Mirror the v1 decoder's family inference for Arrow-specific declarations.
// Decimal128/256 infer base storage from precision unless explicitly Arrow.
fn requires_arrow(kind: &Object, rules: &[Value], arrow_decimal: bool) -> Result<bool> {
    if rules.iter().any(|rule| {
        matches!(
            rule.get("kind").and_then(Value::as_str),
            Some("dictionary" | "run_end" | "encoding_chain")
        )
    }) {
        return Ok(true);
    }
    Ok(match tag(kind)? {
        "extension" | "float16" | "null" | "utf8view" | "binaryview" | "fixedsizebinary"
        | "largeutf8" | "largebinary" | "largelist" | "fixedsizelist" | "listview"
        | "largelistview" | "map" | "denseunion" | "sparseunion" | "decimal32" | "decimal64" => {
            true
        }
        "decimal128" => narrow::<u8>(required(kind, "precision")?)? > 38 || arrow_decimal,
        "decimal256" => narrow::<u8>(required(kind, "precision")?)? <= 38 || arrow_decimal,
        _ => false,
    })
}

fn canonicalize_families(
    entry: &mut Value,
    context: &str,
    in_json: bool,
    depth: usize,
    generated_storage: bool,
) -> Result<()> {
    if depth > 16 {
        return Err(schema("contract exceeds the expanded schema limit"));
    }
    let typed = entry.get("typed_dict").and_then(Value::as_bool) == Some(true);
    if entry.get("family").and_then(Value::as_str) == Some("base") && depth > 1 {
        entry.as_object_mut().unwrap().remove("family");
    }
    for key in ["fields", "excluded"] {
        let fields = entry
            .get_mut(key)
            .and_then(Value::as_array_mut)
            .ok_or_else(|| schema("expected field array"))?;
        for field in fields {
            let field = field
                .as_object_mut()
                .ok_or_else(|| schema("expected field object"))?;
            let declared = field.get("family").map(family).transpose()?;
            if let Some(declared) = declared
                && declared != "base"
                && declared != context
                && !(in_json && declared == "json")
            {
                return Err(schema("field is outside its declared model family"));
            }
            let arrow_decimal = declared == Some("arrow");
            let mut child = object(required(field, "type")?)?;
            let mut rules = array(required(field, "rules")?)?;
            let mut levels = depth + 1;
            let mut inferred_arrow = requires_arrow(child, rules, arrow_decimal)?;
            while matches!(
                tag(child)?,
                "list" | "largelist" | "fixedsizelist" | "listview" | "largelistview"
            ) {
                levels += 1;
                let item = object(required(child, "item")?)?;
                child = object(required(item, "type")?)?;
                rules = array(required(item, "rules")?)?;
                inferred_arrow |= requires_arrow(child, rules, arrow_decimal)?;
            }
            let inferred = if inferred_arrow { "arrow" } else { "base" };
            if (inferred_arrow && context != "arrow")
                || ((typed || inferred_arrow) && declared.is_some_and(|name| name != inferred))
            {
                return Err(schema(
                    "portable field family does not match its declaration",
                ));
            }
            if matches!(
                tag(child)?,
                "extension" | "map" | "denseunion" | "sparseunion"
            ) {
                let mut nested = field.get_mut("type").unwrap();
                for _ in depth + 1..levels {
                    nested = &mut nested["item"]["type"];
                }
                collection_families(nested, levels)?;
            } else if tag(child)? == "struct" {
                let json = in_json || field.get("format").and_then(Value::as_str) == Some("json");
                let family = child
                    .get("family")
                    .map(family)
                    .transpose()?
                    .filter(|name| *name != "base");
                if family.is_some_and(|name| name != context && !(json && name == "json")) {
                    return Err(schema("nested struct is outside its declared model family"));
                }
                let context = family.unwrap_or(context).to_owned();
                let in_json = json && family.is_none();
                let mut nested = field.get_mut("type").unwrap();
                for _ in depth + 1..levels {
                    nested = &mut nested["item"]["type"];
                }
                canonicalize_families(nested, &context, in_json, levels, false)?;
            }
            if inferred_arrow {
                field.insert("family".into(), Value::from("arrow"));
            } else if generated_storage
                || field.get("family").and_then(Value::as_str) == Some("base")
            {
                field.remove("family");
            }
        }
    }
    Ok(())
}

fn collection_families(entry: &mut Value, depth: usize) -> Result<()> {
    if depth > 17 {
        return Err(schema("contract exceeds the expanded schema limit"));
    }
    match tag(object(entry)?)? {
        "extension" => {
            crate::extensions::canonicalize(entry)?;
            // Only generated storage structs omit redundant field families.
            // Opaque can contain an explicitly authored struct.
            if matches!(
                entry["name"].as_str(),
                Some("arrow.variable_shape_tensor" | "arrow.timestamp_with_offset")
            ) {
                canonicalize_families(&mut entry["storage"]["type"], "arrow", false, depth, true)?;
            } else {
                collection_families(&mut entry["storage"]["type"], depth)?;
            }
        }
        "struct" => {
            let family = entry
                .get("family")
                .map(family)
                .transpose()?
                .unwrap_or("base");
            if !matches!(family, "base" | "arrow") {
                return Err(schema("invalid collection child family"));
            }
            canonicalize_families(entry, "arrow", false, depth, false)?;
        }
        "map" => {
            for key in ["key", "value"] {
                collection_families(child_type(entry.get_mut(key))?, depth + 2)?;
            }
        }
        "denseunion" | "sparseunion" => {
            for arm in entry
                .get_mut("variants")
                .and_then(Value::as_array_mut)
                .ok_or_else(|| schema("invalid variants"))?
            {
                collection_families(child_type(arm.get_mut("item"))?, depth + 1)?;
            }
        }
        "list" | "largelist" | "fixedsizelist" | "listview" | "largelistview" => {
            collection_families(child_type(entry.get_mut("item"))?, depth + 1)?
        }
        _ => (),
    }
    Ok(())
}

fn child_type(item: Option<&mut Value>) -> Result<&mut Value> {
    item.and_then(|c| c.get_mut("type"))
        .ok_or_else(|| schema("missing collection child"))
}

fn extra(value: &Value) -> Result<bool> {
    match text(value)? {
        "ignore" => Ok(true),
        "forbid" => Ok(false),
        _ => Err(schema("invalid extra field policy")),
    }
}

impl Builder<'_, '_> {
    fn structure(
        &mut self,
        entry: &Object,
        depth: usize,
        path: &mut Vec<String>,
        root: bool,
        retained: bool,
    ) -> Result<(Arc<Node>, Bindings)> {
        let optional = if root {
            &[][..]
        } else {
            &["family", "typed_dict"][..]
        };
        keys(entry, &["kind", "fields", "excluded", "extra"], optional)?;
        let declared_family = entry
            .get("family")
            .map(family)
            .transpose()?
            .unwrap_or("base");
        let typed = entry
            .get("typed_dict")
            .map(flag)
            .transpose()?
            .unwrap_or(false);
        let ignore_extras = extra(&entry["extra"])?;
        let active = array(&entry["fields"])?;
        let excluded = array(&entry["excluded"])?;
        if active.is_empty()
            || (typed && (ignore_extras || !excluded.is_empty() || declared_family != "base"))
        {
            return Err(schema("invalid portable struct declaration"));
        }
        self.budget.node(depth, 1)?;
        let mut binding = Bindings {
            fields: Vec::with_capacity(active.len()),
            aliases: HashMap::new(),
            ignore_extras,
        };
        let mut fields = Vec::with_capacity(active.len());
        let mut lookup = HashMap::new();
        let mut max_key_chars = 0;
        let mut previous_position = None;
        let mut names = HashSet::new();
        for (index, value) in active.iter().chain(excluded).enumerate() {
            let is_active = index < active.len();
            let field = object(value)?;
            let common = [
                "name",
                "alias",
                "accept",
                "allow_name",
                "nullable",
                "type",
                "rules",
                "position",
                "if_present",
            ];
            keys(
                field,
                &common[..if is_active { 7 } else { 9 }],
                &["family", "format"],
            )?;
            if let Some(value) = field.get("family") {
                family(value)?;
            }
            let name = text(&field["name"])?;
            if name.is_empty() || (!typed && name.starts_with("__")) || !names.insert(name) {
                return Err(schema("invalid or duplicate portable field name"));
            }
            let alias = if field["alias"].is_null() {
                None
            } else {
                Some(text(&field["alias"])?)
            };
            let alternatives = array(&field["accept"])?;
            let allow_name = flag(&field["allow_name"])?;
            if (alias.is_none() && (!alternatives.is_empty() || allow_name))
                || (typed && (alias.is_some() || field.contains_key("format")))
                || alias == Some(name)
            {
                return Err(schema("invalid portable field alias"));
            }
            let primary = alias.unwrap_or(name);
            let ignored = if is_active {
                false
            } else {
                let position: usize = narrow(&field["position"])?;
                if previous_position.is_some_and(|previous| position <= previous)
                    || position > index
                {
                    return Err(schema("invalid portable exclusion position"));
                }
                previous_position = Some(position);
                if field["if_present"].is_null() {
                    ignore_extras
                } else {
                    extra(&field["if_present"])?
                }
            };
            path.push(name.to_owned());
            for spelling in std::iter::once(Ok((name, alias.is_some())))
                .chain(alias.map(|alias| Ok((alias, false))))
                .chain(
                    alternatives
                        .iter()
                        .map(|item| text(item).map(|name| (name, false))),
                )
            {
                let (spelling, is_python) = spelling?;
                let decision = if is_active {
                    if is_python && !allow_name {
                        NameBinding::Forbidden(index)
                    } else {
                        NameBinding::Active(index)
                    }
                } else if ignored {
                    NameBinding::Ignore
                } else {
                    NameBinding::Extra
                };
                self.budget.charge(256 + 4 * spelling.len())?;
                if spelling.is_empty()
                    || binding
                        .aliases
                        .insert(spelling.to_owned(), decision)
                        .is_some()
                {
                    return Err(schema("conflicting field spellings"));
                }
                if retained && is_active && spelling.contains('\0') && (!is_python || allow_name) {
                    self.reject("arrow_field_name", path);
                }
            }
            let data_type = object(&field["type"])?;
            let parent_embedded = self.inside_embedded;
            if let Some(format) = field.get("format").filter(|format| !format.is_null()) {
                if format.as_str() != Some("json") || !matches!(tag(data_type)?, "struct" | "list")
                {
                    return Err(schema("invalid portable field format"));
                }
                if retained && is_active {
                    if parent_embedded {
                        return Err(schema("formats target overlapping fields"));
                    }
                    self.inside_embedded = true;
                    Self::reject_host(&mut self.embedded, "embedded_format", path);
                    self.reject("arrow_embedded_format", path);
                }
            }
            if !root && retained && (ignore_extras || !excluded.is_empty()) {
                self.reject("arrow_nested_alias", &path[..path.len() - 1]);
            }
            if !root && retained && (!alternatives.is_empty() || allow_name) {
                self.reject("arrow_nested_alias", &path[..path.len() - 1]);
            }

            self.budget.node(depth, 1)?;
            let field_node = self.node(
                data_type,
                array(&field["rules"])?,
                flag(&field["nullable"])?,
                depth,
                path,
                retained && is_active,
            )?;
            self.inside_embedded = parent_embedded;
            path.pop();
            if is_active {
                let name_id = self.names.len() as u32;
                self.names.push(name.to_owned());
                self.physical_names.push(primary.to_owned());
                lookup.insert(name.to_owned(), index);
                max_key_chars = max_key_chars.max(name.chars().count());
                fields.push(Field {
                    name_id,
                    node: field_node,
                });
                binding.fields.push(FieldBinding {
                    embedded: field.get("format").is_some_and(|f| !f.is_null()),
                    name: name.to_owned(),
                    primary: primary.to_owned(),
                    plain_json_key: !primary.bytes().any(|b| b < 32 || matches!(b, b'"' | b'\\')),
                });
            }
        }
        Ok((
            Arc::new(Node::Struct {
                union: None,
                fields,
                lookup,
                max_key_chars,
            }),
            binding,
        ))
    }

    fn reject(&mut self, feature: &'static str, path: &[String]) {
        if self.unsupported.is_none() {
            self.unsupported = Some(Unsupported {
                feature,
                path: path.to_vec(),
            });
        }
    }

    fn reject_host(target: &mut Option<Unsupported>, feature: &'static str, path: &[String]) {
        if target.is_none() {
            *target = Some(Unsupported {
                feature,
                path: path.to_vec(),
            });
        }
    }

    fn node(
        &mut self,
        entry: &Object,
        rules: &[Value],
        nullable: bool,
        depth: usize,
        path: &mut Vec<String>,
        retained: bool,
    ) -> Result<Arc<Node>> {
        let kind = tag(entry)?;
        let mut layers = Vec::new();
        let mut filtered;
        let mut rules = rules;
        if self.nested
            && let Some(pos) = rules.iter().position(|r| {
                matches!(
                    r["kind"].as_str(),
                    Some("dictionary" | "run_end" | "encoding_chain")
                )
            })
        {
            let marker = object(&rules[pos])?;
            let chain = if tag(marker)? == "encoding_chain" {
                keys(marker, &["kind", "layers"], &[])?;
                let chain = array(&marker["layers"])?;
                if !(2..=32).contains(&chain.len()) {
                    return Err(schema("invalid encoding chain length"));
                }
                chain
            } else {
                &rules[pos..=pos]
            };
            self.budget.node(depth, chain.len())?;
            for layer in chain {
                use licanius_engine::schema::Storage;
                let layer = object(layer)?;
                let dict = match tag(layer)? {
                    "dictionary" => true,
                    "run_end" => false,
                    _ => return Err(schema("invalid encoding layer")),
                };
                let key = if dict { "index_type" } else { "run_end_type" };
                keys(layer, &["kind", key], &[])?;
                let width = object(&layer[key])?;
                keys(width, &["kind", "name"], &[])?;
                if tag(width)? != "physical_type" {
                    return Err(schema("expected physical type"));
                }
                let width = declaration::primitive(text(&width["name"])?)?.into();
                let storage = if dict {
                    Storage::Dictionary(width)
                } else {
                    Storage::RunEnd(width)
                };
                storage
                    .validate(licanius_engine::ScalarType::Int32)
                    .map_err(schema)?;
                if retained
                    && matches!(storage, Storage::Dictionary(_))
                    && matches!(layers.last(), Some(Storage::Dictionary(_)))
                {
                    Self::reject_host(&mut self.ipc_only, "adjacent_ipc_dictionaries", path);
                }
                layers.push(storage);
                if retained && !dict {
                    Self::reject_host(&mut self.table_unsupported, "arrow_js_layout", path);
                }
            }
            if retained {
                Self::reject_host(&mut self.record_unsupported, "arrow_only_scalar", path);
                Self::reject_host(&mut self.json_unsupported, "encoded_json_field", path);
                Self::reject_host(&mut self.output_unsupported, "arrow_scalar_output", path);
                Self::reject_host(&mut self.text_unsupported, "arrow_text_plan", path);
            }
            if pos == 0 {
                rules = &rules[1..];
            } else if pos + 1 == rules.len() {
                rules = &rules[..pos];
            } else {
                // The decoded document bounds a temporary rule copy. Avoid
                // compounding earlier field reservations for each copy.
                self.budget.charge(self.decoded_bytes)?;
                filtered = rules.to_vec();
                filtered.remove(pos);
                rules = &filtered;
            }
            if rules.iter().any(|r| {
                matches!(
                    r["kind"].as_str(),
                    Some("dictionary" | "run_end" | "encoding_chain")
                )
            }) {
                return Err(schema("multiple storage markers"));
            }
        }
        if kind == "extension" {
            use licanius_engine::schema::Storage;
            self.budget.node(depth, 1)?;
            let extension = crate::extensions::descriptor(entry, rules, layers.len())?;
            let storage = &entry["storage"];
            self.extension_depth += 1;
            let child = self.node(
                object(&storage["type"])?,
                array(&storage["rules"])?,
                nullable,
                depth,
                path,
                retained,
            )?;
            self.extension_depth -= 1;
            let Node::Nullable { storage, inner, .. } = child.as_ref() else {
                return Err(schema("invalid storage"));
            };
            if retained {
                Self::reject_host(&mut self.record_unsupported, "arrow_only_scalar", path);
                Self::reject_host(&mut self.json_unsupported, "arrow_only_scalar", path);
                Self::reject_host(&mut self.output_unsupported, "arrow_scalar_output", path);
                Self::reject_host(&mut self.text_unsupported, "arrow_text_plan", path);
                let outer = matches!(layers.last(), Some(Storage::Dictionary(_)));
                let inner = matches!(storage.first(), Some(Storage::Dictionary(_)));
                if outer && inner {
                    Self::reject_host(&mut self.ipc_only, "adjacent_ipc_dictionaries", path);
                }
                if outer || inner {
                    Self::reject_host(&mut self.ambiguous, "ambiguous_extension_placement", path);
                }
            }
            layers.extend_from_slice(storage);
            if layers.len() > 32 {
                return Err(schema("too many encoding layers"));
            }
            return Ok(Arc::new(Node::Nullable {
                nullable,
                inner: Arc::clone(inner),
                extension: Some(extension),
                storage: layers.into_boxed_slice(),
            }));
        }
        if retained
            && matches!(
                kind,
                "largelist"
                    | "fixedsizelist"
                    | "listview"
                    | "largelistview"
                    | "map"
                    | "denseunion"
                    | "sparseunion"
            )
        {
            Self::reject_host(&mut self.record_unsupported, "arrow_only_scalar", path);
            Self::reject_host(&mut self.json_unsupported, "arrow_only_scalar", path);
            Self::reject_host(&mut self.output_unsupported, "arrow_scalar_output", path);
            Self::reject_host(&mut self.text_unsupported, "arrow_text_plan", path);
            if matches!(kind, "listview" | "largelistview") {
                Self::reject_host(&mut self.table_unsupported, "arrow_js_layout", path);
            }
        }
        let inner = match kind {
            "struct" => {
                if !rules.is_empty() {
                    return Err(schema("structs admit no scalar rules"));
                }
                let (node, bindings) = self.structure(entry, depth + 1, path, false, retained)?;
                if retained {
                    self.host_bindings
                        .insert(Arc::as_ptr(&node) as usize, bindings);
                }
                node
            }
            "map" | "denseunion" | "sparseunion" => {
                let mapping = kind == "map";
                let mut ids = Vec::new();
                let mut children = Vec::new();
                let mut sorted = false;
                let mut unique = false;
                if mapping {
                    keys(
                        entry,
                        &["kind", "key", "value", "keys_sorted", "unique_keys"],
                        &[],
                    )?;
                    sorted = flag(&entry["keys_sorted"])?;
                    unique = flag(&entry["unique_keys"])?;
                    self.budget.node(depth + 1, 2)?;
                    children.extend([("key", &entry["key"]), ("value", &entry["value"])]);
                } else {
                    keys(entry, &["kind", "variants"], &[])?;
                    let arms = array(&entry["variants"])?;
                    if !rules.is_empty() || !(1..=128).contains(&arms.len()) {
                        return Err(schema("invalid union declaration"));
                    }
                    for arm in arms {
                        let arm = object(arm)?;
                        keys(arm, &["type_id", "name", "item"], &[])?;
                        let id = &arm["type_id"];
                        let value = narrow::<i8>(id)?;
                        if tag(object(id)?)? != "i64" || value < 0 || ids.contains(&value) {
                            return Err(schema("invalid union type ID"));
                        }
                        ids.push(value);
                        children.push((text(&arm["name"])?, &arm["item"]));
                    }
                }
                let level = depth + 1 + usize::from(mapping);
                self.budget.node(level, 1 + children.len())?;
                let mut lookup = HashMap::new();
                let mut fields = Vec::new();
                let mut max_key_chars = 0;
                for (i, (name, child)) in children.into_iter().enumerate() {
                    if name.is_empty() || lookup.insert(name.to_owned(), i).is_some() {
                        return Err(schema("invalid collection child name"));
                    }
                    let child = object(child)?;
                    keys(child, &["type", "nullable", "rules"], &[])?;
                    let nullable = flag(&child["nullable"])?;
                    if nullable && (!mapping || i == 0) {
                        return Err(schema("nullable map key or union variant"));
                    }
                    let ty = object(&child["type"])?;
                    if mapping && i == 0 {
                        let domain = tag(ty)?;
                        if domain == "null"
                            || unique
                                && !matches!(
                                    domain,
                                    "int8"
                                        | "int16"
                                        | "int32"
                                        | "int64"
                                        | "uint8"
                                        | "uint16"
                                        | "uint32"
                                        | "uint64"
                                        | "utf8"
                                        | "largeutf8"
                                        | "binary"
                                        | "largebinary"
                                )
                        {
                            return Err(schema("invalid map key domain"));
                        }
                    }
                    path.push(name.to_owned());
                    if retained && name.contains('\0') {
                        self.reject("arrow_field_name", path);
                    }
                    let node =
                        self.node(ty, array(&child["rules"])?, nullable, level, path, retained)?;
                    path.pop();
                    let name_id = self.names.len() as u32;
                    self.names.push(name.to_owned());
                    self.physical_names.push(name.to_owned());
                    max_key_chars = max_key_chars.max(name.chars().count());
                    fields.push(Field { name_id, node });
                }
                let inner = Arc::new(Node::Struct {
                    fields,
                    lookup,
                    max_key_chars,
                    union: (!mapping).then_some(UnionLayout {
                        dense: kind == "denseunion",
                        ids,
                    }),
                });
                if mapping {
                    let bounds = declaration::list_rules(rules)?;
                    Arc::new(Node::List {
                        layout: ListLayout::Map { sorted, unique },
                        minimum: bounds.min.map(|n| n as usize),
                        maximum: bounds.max.map(|n| n as usize),
                        item: Arc::new(Node::Nullable {
                            extension: None,
                            storage: Default::default(),
                            nullable: false,
                            inner,
                        }),
                    })
                } else {
                    inner
                }
            }
            "list" | "largelist" | "fixedsizelist" | "listview" | "largelistview" => {
                let layout = if kind == "fixedsizelist" {
                    keys(entry, &["kind", "item", "list_size"], &[])?;
                    let width = &entry["list_size"];
                    let size = narrow::<i32>(width)?;
                    if tag(object(width)?)? != "i64" || size < 0 {
                        return Err(schema("invalid fixed list size"));
                    }
                    ListLayout::Fixed(size)
                } else {
                    keys(entry, &["kind", "item"], &[])?;
                    match kind {
                        "largelist" => ListLayout::Large,
                        "listview" => ListLayout::View,
                        "largelistview" => ListLayout::LargeView,
                        _ => ListLayout::List,
                    }
                };
                self.budget.node(depth + 1, 2)?;
                let item = object(&entry["item"])?;
                keys(item, &["type", "nullable", "rules"], &[])?;
                let bounds = declaration::list_rules(rules)?;
                let child = self.node(
                    object(&item["type"])?,
                    array(&item["rules"])?,
                    flag(&item["nullable"])?,
                    depth + 1,
                    path,
                    retained,
                )?;
                Arc::new(Node::List {
                    layout,
                    minimum: bounds.min.map(|n| n as usize),
                    maximum: bounds.max.map(|n| n as usize),
                    item: child,
                })
            }
            _ => {
                self.budget.node(depth, 1)?;
                let exact = declaration::exact_format(entry)?
                    .map(|format| declaration::exact_rules(format, rules))
                    .transpose()?;
                let primitive = if exact.is_some() {
                    // The shared compiler reserves Int32 slots for its exact kernels.
                    PrimitiveType::Int32
                } else if kind == "fixedsizebinary" {
                    keys(entry, &["kind", "byte_width"], &[])?;
                    let width = &entry["byte_width"];
                    if tag(object(width)?)? != "i64" {
                        return Err(schema("expected i64 byte width"));
                    }
                    let width = narrow::<i32>(width)?;
                    if width < 0 {
                        return Err(schema("negative byte width"));
                    }
                    PrimitiveType::FixedSizeBinary(width)
                } else {
                    keys(entry, &["kind"], &["annotation"])?;
                    if let Some(label) = entry.get("annotation") {
                        let expected = match text(label)? {
                            "int" => "int64",
                            "float" => "float64",
                            "bool" => "bool",
                            "str" => "utf8",
                            "bytes" => "binary",
                            _ => return Err(schema("unknown annotation label")),
                        };
                        if kind != expected {
                            return Err(schema("incompatible annotation label"));
                        }
                    }
                    declaration::primitive(kind)?
                };
                let index = self.fields.len();
                let name = if self.nested {
                    format!("leaf{index}")
                } else {
                    path.last()
                        .ok_or_else(|| schema("scalar root requires a field name"))?
                        .clone()
                };
                let mut spec = FieldSpec {
                    name,
                    primitive,
                    nullable,
                    lower: None,
                    upper: None,
                    rules: Default::default(),
                };
                let (storage, scalar) = if exact.is_none() {
                    declaration::scalar_rules(&mut spec, rules, self.budget)?
                } else {
                    (ArrowStorage::Flat, None)
                };
                if retained {
                    if let Some(rules) = &exact {
                        let layout = rules.layout();
                        if matches!(layout.kind, ExactKind::Timestamp(_))
                            && !matches!(layout.zone, None | Some("UTC"))
                        {
                            Self::reject_host(
                                &mut self.record_unsupported,
                                "record_timestamp_timezone",
                                path,
                            );
                        }
                    }
                    if primitive.arrow_only() {
                        Self::reject_host(&mut self.record_unsupported, "arrow_only_scalar", path);
                        Self::reject_host(&mut self.json_unsupported, "arrow_only_scalar", path);
                        Self::reject_host(
                            &mut self.output_unsupported,
                            "arrow_scalar_output",
                            path,
                        );
                    }
                    // Record inputs carry logical values independently of Arrow storage.
                    if storage != ArrowStorage::Flat {
                        Self::reject_host(&mut self.json_unsupported, "encoded_json_field", path);
                    }
                    if self.nested && storage != ArrowStorage::Flat {
                        return Err(schema("nested Arrow scalar storage must be unencoded"));
                    }
                    // JS can preserve these extension storage buffers directly.
                    // Retain the existing IPC-only restriction on ordinary plans.
                    if self.extension_depth != 0
                        && (exact.is_some()
                            || matches!(
                                primitive,
                                PrimitiveType::LargeBinary | PrimitiveType::LargeUtf8
                            ))
                    {
                        self.direct_table = true;
                    } else if self.table_unsupported.is_none()
                        && (storage != ArrowStorage::Flat
                            || exact.is_some()
                            || matches!(
                                primitive,
                                PrimitiveType::LargeBinary
                                    | PrimitiveType::LargeUtf8
                                    | PrimitiveType::Utf8View
                                    | PrimitiveType::BinaryView
                            ))
                    {
                        self.table_unsupported = Some(Unsupported {
                            feature: "arrow_js_layout",
                            path: path.to_vec(),
                        });
                    }
                    self.fields.push(spec);
                    self.storage.push(storage);
                    self.scalar.push(scalar);
                    self.exact.push(exact.map(Box::new));
                } else {
                    // Exclusion changes binding, but does not legitimize invalid rules.
                    CompiledSchema::with_scalar_rules(vec![spec], vec![storage], vec![scalar])
                        .map_err(|_| schema("invalid excluded field declaration"))?;
                }
                Arc::new(Node::Scalar { index })
            }
        };
        Ok(Arc::new(Node::Nullable {
            extension: None,
            nullable,
            inner,
            storage: layers.into_boxed_slice(),
        }))
    }
}

fn field_path(value: &Value) -> Result<Vec<&str>> {
    let entry = object(value)?;
    keys(entry, &["kind", "path"], &[])?;
    let segments = array(&entry["path"])?;
    if tag(entry)? != "field" || !(1..=16).contains(&segments.len()) {
        return Err(schema("invalid field reference"));
    }
    segments.iter().map(text).collect()
}

fn dataset_field(value: &Value) -> Result<&str> {
    let path = field_path(value)?;
    if path.len() != 1 {
        return Err(schema("dataset fields must be top-level"));
    }
    Ok(path[0])
}

fn rule_id(value: &Value) -> Result<&str> {
    let id = text(value)?;
    if id.is_empty() || id.len() > 64 || !id.is_ascii() {
        return Err(schema("invalid rule identifier"));
    }
    Ok(id)
}

fn fail_null(value: &Value) -> Result<bool> {
    match text(value)? {
        "skip" => Ok(false),
        "fail" => Ok(true),
        _ => Err(schema("invalid null policy")),
    }
}

fn predicates(value: &Value) -> Result<Vec<predicate::Declaration<'_>>> {
    let declarations = array(value)?;
    if declarations.len() > 128 {
        return Err(schema("too many predicates"));
    }
    let mut left = 1024;
    declarations
        .iter()
        .map(|value| {
            let entry = object(value)?;
            let members = ["kind", "rule_id", "expression", "on_null", "scope"];
            let scope = match tag(entry)? {
                "row" => {
                    keys(entry, &members[..4], &[])?;
                    Vec::new()
                }
                "item" => {
                    keys(entry, &members, &[])?;
                    field_path(&entry["scope"])?
                }
                _ => return Err(schema("unknown predicate declaration")),
            };
            let mut instructions = Vec::new();
            expression(&entry["expression"], 1, &mut left, &mut instructions)?;
            Ok((
                rule_id(&entry["rule_id"])?,
                scope,
                fail_null(&entry["on_null"])?,
                instructions,
            ))
        })
        .collect()
}

fn expression<'a>(
    value: &'a Value,
    depth: usize,
    remaining: &mut usize,
    out: &mut Vec<predicate::Instruction<'a>>,
) -> Result<()> {
    if depth > 16 || *remaining == 0 {
        return Err(schema("predicate expression exceeds its limits"));
    }
    *remaining -= 1;
    let entry = object(value)?;
    let kind = tag(entry)?;
    let (opcode, count, left, right) = match kind {
        "compare" => {
            keys(entry, &["kind", "left", "right", "op"], &[])?;
            let op = text(&entry["op"])?;
            let index = ["==", "!=", "<", "<=", ">", ">="]
                .iter()
                .position(|name| *name == op)
                .ok_or_else(|| schema("unknown predicate operator"))?;
            (
                index as u8,
                0,
                field_path(&entry["left"])?,
                field_path(&entry["right"])?,
            )
        }
        "all" | "any" => {
            keys(entry, &["kind", "expressions"], &[])?;
            let children = array(&entry["expressions"])?;
            if !(2..=*remaining).contains(&children.len()) {
                return Err(schema("invalid compound predicate"));
            }
            for child in children {
                expression(child, depth + 1, remaining, out)?;
            }
            (
                if kind == "all" { 6 } else { 7 },
                children.len(),
                Vec::new(),
                Vec::new(),
            )
        }
        "not" => {
            keys(entry, &["kind", "expression"], &[])?;
            expression(&entry["expression"], depth + 1, remaining, out)?;
            (8, 1, Vec::new(), Vec::new())
        }
        _ => return Err(schema("unknown predicate expression")),
    };
    out.push((opcode, count, left, right));
    Ok(())
}

fn dataset_rules(value: &Value) -> Result<Vec<dataset::Declaration<'_>>> {
    let entries = array(value)?;
    if entries.len() > 128 {
        return Err(schema("too many dataset rules"));
    }
    entries
        .iter()
        .map(|value| {
            let entry = object(value)?;
            let kind = tag(entry)?;
            let members: &[&str] = match kind {
                "monotonic" => &["kind", "rule_id", "field", "strict", "on_null"],
                "sequence_step" => &["kind", "rule_id", "field", "step", "on_null"],
                "group_count" => &["kind", "rule_id", "by", "lower", "upper"],
                "group_sum" => &[
                    "kind", "rule_id", "field", "by", "lower", "upper", "on_null",
                ],
                _ => return Err(schema("unknown dataset rule")),
            };
            keys(entry, members, &[])?;
            let bound = |value: &Value| -> Result<Option<(bool, [u8; 40])>> {
                if value.is_null() {
                    return Ok(None);
                }
                let decimal = value["kind"].as_str() == Some("coefficient");
                let value = if decimal {
                    wrapped(value, "coefficient")?
                } else {
                    value
                };
                Ok(Some((decimal, declaration::wide_integer(integer(value)?)?)))
            };
            let mut keys = Vec::new();
            if let Some(by) = entry.get("by") {
                let paths = array(by)?;
                if !(1..=8).contains(&paths.len()) {
                    return Err(schema("invalid group key count"));
                }
                keys = paths.iter().map(dataset_field).collect::<Result<_>>()?;
            }
            let kind = match kind {
                "monotonic" => "Monotonic",
                "sequence_step" => "SequenceStep",
                "group_count" => "GroupCount",
                _ => "GroupSum",
            };
            let step = entry
                .get("step")
                .map(narrow::<i128>)
                .transpose()?
                .unwrap_or(0);
            if step.unsigned_abs() > u128::from(u64::MAX) {
                return Err(schema("invalid sequence step"));
            }
            Ok(dataset::Declaration {
                kind,
                id: rule_id(&entry["rule_id"])?,
                field: entry.get("field").map(dataset_field).transpose()?,
                keys,
                fail_null: entry
                    .get("on_null")
                    .map(fail_null)
                    .transpose()?
                    .unwrap_or(false),
                strict: entry.get("strict").map(flag).transpose()?.unwrap_or(false),
                step,
                lower: entry.get("lower").map(bound).transpose()?.flatten(),
                upper: entry.get("upper").map(bound).transpose()?.flatten(),
            })
        })
        .collect()
}
