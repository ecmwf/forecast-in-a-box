import importlib.metadata
import json
import pathlib
import urllib.parse

from cascade.low.func import Either
from earthkit.workflows.fluent import Action, NodeMetadataContext, create_task_instance, from_source
from earthkit.workflows.metadata import Artifacts, BuilderMetadata, NodeMetadata, Requirements
from fiab_core.artifacts import ArtifactsProvider, CompositeArtifactId
from fiab_core.fable import (
    ActionLookup,
    BlockConfigurationOption,
    BlockExpansion,
    BlockFactory,
    BlockFactoryCatalogue,
    BlockFactoryId,
    BlockInstance,
    BlockInstanceId,
    BlockInstanceOutput,
    BlueprintTemplate,
    BlueprintTemplateBlock,
    BlueprintTemplateExampleInput,
    ConfigurationOptionId,
    ConfigurationOptionRestriction,
    NoOutput,
    RawOutput,
    UrlDataFormat,
)
from fiab_core.plugin import BlockValidation, Error, Plugin
from fiab_core.types import ArtifactType, ClosedEnumType, FableType, FloatType, IntType, NoneType, StringType, UnionType, parse

TEXT = ConfigurationOptionId("text")
DURATION = ConfigurationOptionId("duration")
CHECKPOINT = ConfigurationOptionId("checkpoint")
AMOUNT = ConfigurationOptionId("amount")
FNAME = ConfigurationOptionId("fname")
IMAGES = ConfigurationOptionId("images")
PATH_ROOT = ConfigurationOptionId("path_root")
DEPTH = ConfigurationOptionId("depth")


def _get_checkpoint_enum_type() -> FableType:
    available = ArtifactsProvider.get_artifacts_lookup()
    values = [CompositeArtifactId.to_str(k) for k in available]
    return ClosedEnumType(values, subtype=ArtifactType())


catalogue = lambda: BlockFactoryCatalogue(
    factories={
        BlockFactoryId("source_42"): BlockFactory(
            kind="source",
            title="Source 42",
            description="Returns 42",
            configuration_options={},
            inputs=[],
        ),
        BlockFactoryId("source_text"): BlockFactory(
            kind="source",
            title="Source Text",
            description="Returns the input text, or a default when the text is an explicit null",
            configuration_options={
                TEXT: BlockConfigurationOption(title="", description="", value_type=UnionType([StringType(), NoneType()]))
            },
            inputs=[],
        ),
        BlockFactoryId("source_sleep"): BlockFactory(
            kind="source",
            title="Source Sleep",
            description="Sleeps for a duration, then retuns the input text",
            configuration_options={
                TEXT: BlockConfigurationOption(title="", description="", value_type=StringType()),
                DURATION: BlockConfigurationOption(title="", description="", value_type=FloatType()),
            },
            inputs=[],
        ),
        BlockFactoryId("source_filesize"): BlockFactory(
            kind="source",
            title="File Size Source",
            description="Returns the size of the given checkpoint file as a string",
            configuration_options={
                CHECKPOINT: BlockConfigurationOption(
                    title="Checkpoint",
                    description="The checkpoint whose downloaded file size to report",
                    value_type=_get_checkpoint_enum_type(),
                ),
            },
            inputs=[],
        ),
        BlockFactoryId("transform_increment"): BlockFactory(
            kind="transform",
            title="Increment",
            description="Adds the amount to the input",
            configuration_options={AMOUNT: BlockConfigurationOption(title="", description="", value_type=IntType())},
            inputs=["a"],
        ),
        BlockFactoryId("product_join"): BlockFactory(
            kind="product",
            title="Join",
            description="Adds the two inputs together",
            configuration_options={},
            inputs=["a", "b"],
        ),
        BlockFactoryId("sink_file"): BlockFactory(
            kind="sink",
            title="File",
            description="Saves the input to a file",
            configuration_options={FNAME: BlockConfigurationOption(title="", description="", value_type=StringType())},
            inputs=["data"],
        ),
        BlockFactoryId("sink_filetree"): BlockFactory(
            kind="sink",
            title="File Tree",
            description="Saves the input to a single file nested in `depth` directories below path_root",
            configuration_options={
                PATH_ROOT: BlockConfigurationOption(title="Path Root", description="", value_type=StringType()),
                DEPTH: BlockConfigurationOption(title="Depth", description="", value_type=IntType()),
            },
            inputs=["data"],
        ),
        BlockFactoryId("sink_image"): BlockFactory(
            kind="sink",
            title="Image",
            description="Generates png images, one per task, using the input number shifted by 10 * task index as the grayscale",
            configuration_options={
                IMAGES: BlockConfigurationOption(
                    title="Images",
                    description="How many images to generate, each as its own task",
                    value_type=IntType(),
                    default_value="1",
                )
            },
            inputs=["data"],
        ),
    }
)


_SINK_BUILDER_METADATA = BuilderMetadata(display_name="The Display Name", dimension_kvs=[("dimOne", "valOne")])


def validator(factory_id: BlockFactoryId, instance: BlockInstance, inputs: dict[str, BlockInstanceOutput]) -> BlockValidation:
    restrictions: ConfigurationOptionRestriction = {}
    if factory_id == BlockFactoryId("transform_increment"):
        restrictions = {AMOUNT: parse("enumClosed[int](1,2,3)")}
    if factory_id in ("sink_file",):
        return BlockValidation(Either.ok(RawOutput(type_fqn="bytes", mime_type="text/plain")), restrictions)
    elif factory_id in ("sink_filetree",):
        return BlockValidation(
            Either.ok(RawOutput(type_fqn="bytes", mime_type="text/plain", fetchable=True, url_dataformat=UrlDataFormat.gribdir)),
            restrictions,
        )
    elif factory_id in ("sink_image",):
        return BlockValidation(Either.ok(RawOutput(type_fqn="bytes", mime_type="image/png")), restrictions)
    elif factory_id in ("source_sleep", "source_text", "source_filesize"):
        return BlockValidation(Either.ok(RawOutput(type_fqn="str", mime_type="text/plain")), restrictions)
    elif factory_id in ("source_42", "transform_increment", "product_join"):
        return BlockValidation(Either.ok(RawOutput(type_fqn="int")), restrictions)
    else:
        raise TypeError(f"unexpected factory {factory_id}")


def expander(output: BlockInstanceOutput) -> list[BlockExpansion]:
    if isinstance(output, RawOutput):
        if output.type_fqn == "int":
            return [
                BlockExpansion(
                    factory=BlockFactoryId("transform_increment"),
                    restrictions={AMOUNT: parse("enumClosed[int](1,2,3)")},
                ),
                BlockExpansion(factory=BlockFactoryId("product_join")),
                BlockExpansion(factory=BlockFactoryId("sink_file")),
                BlockExpansion(factory=BlockFactoryId("sink_filetree")),
                BlockExpansion(factory=BlockFactoryId("sink_image")),
            ]
        if output.type_fqn in ("str", "bytes"):
            return [
                BlockExpansion(factory=BlockFactoryId("sink_file")),
                BlockExpansion(factory=BlockFactoryId("sink_filetree")),
            ]
    return []


def _local_dist_spec(dist_name: str) -> str | None:
    try:
        direct_url = importlib.metadata.distribution(dist_name).read_text("direct_url.json")
        if not direct_url:
            return None
        dist = json.loads(direct_url)
        url: str = dist.get("url", "")
        if not url.startswith("file:"):
            return None
        path = urllib.parse.unquote(urllib.parse.urlparse(url).path)
        is_editable = bool(dist.get("dir_info", {}).get("editable", False))
        return f"-e {path}" if is_editable else path
    except Exception:
        return None


def _environment_spec() -> list[str]:
    """The worker environment specification for this plugin.

    When installed from a local source tree (editable or direct path), workers receive that
    local path (plus `fiab-core`'s local path if it is also locally installed). Otherwise
    falls back to the pinned release.
    """
    self_version = importlib.metadata.version("fiab-plugin-test")
    self_spec = _local_dist_spec("fiab-plugin-test")
    if self_spec is None:
        return [f"fiab-plugin-test=={self_version}"]
    specs = [self_spec]
    core_spec = _local_dist_spec("fiab-core")
    if core_spec is not None:
        specs.append(core_spec)
    return specs


def _sink_image_task(data: Action, idx: int) -> Action:
    """Maps the sink_image runtime with the given task index, labelling the resulting node by that index."""
    payload = create_task_instance("fiab_plugin_test.runtime.sink_image", static_input_kw={"idx": idx})
    builder = BuilderMetadata(display_name=f"Image #{idx}", dimension_kvs=[("idx", str(idx))])
    return data.map(payload, node_metadata=NodeMetadata(builder=builder))


def compiler(lookup: ActionLookup, factory_id: BlockFactoryId, instance: BlockInstance) -> Either[Action, Error]:  # ty:ignore[invalid-type-arguments] # semigroup
    spec = _environment_spec()
    with NodeMetadataContext(requirements=Requirements(environment=spec)):
        # with NodeMetadataContext(requirements=Requirements(environment=["-e /home/dev/src/fiab-plugin-test"])): # TODO handle the ssh:// scenario intelligently
        if factory_id == "source_42":
            action = from_source(create_task_instance("fiab_plugin_test.runtime.source_42"))
        elif factory_id == "source_text":
            text = instance.configuration_values[TEXT]
            # NOTE an explicit null is a valid value here -- the default is imputed at runtime
            if text is not None and not isinstance(text, str):
                return Either.error(f"Invalid type for {TEXT!r}: expected str or None, got {type(text).__name__}")
            action = from_source(create_task_instance("fiab_plugin_test.runtime.source_text", static_input_kw={"text": text}))
        elif factory_id == "source_sleep":
            text = instance.configuration_values[TEXT]
            duration = instance.configuration_values[DURATION]
            if not isinstance(text, str):
                return Either.error(f"Invalid type for {TEXT!r}: expected str, got {type(text).__name__}")
            if not isinstance(duration, float):
                return Either.error(f"Invalid type for {DURATION!r}: expected float, got {type(duration).__name__}")
            action = from_source(
                create_task_instance("fiab_plugin_test.runtime.source_sleep", static_input_kw={"text": text, "duration": duration})
            )
        elif factory_id == "source_filesize":
            artifact_id = instance.configuration_values[CHECKPOINT]
            if not isinstance(artifact_id, CompositeArtifactId):
                return Either.error(f"Invalid type for {CHECKPOINT!r}: expected artifact id, got {type(artifact_id).__name__}")
            local_path = ArtifactsProvider.get_artifact_local_path(artifact_id)
            payload = create_task_instance(
                "fiab_plugin_test.runtime.source_filesize",
                static_input_kw={"path": str(local_path)},
            )
            with NodeMetadataContext(artifacts=Artifacts(artifact_urls={CompositeArtifactId.to_str(artifact_id): ""})):
                action = from_source(payload)
        elif factory_id == "transform_increment":
            a = lookup[instance.input_ids["a"]]
            amount = instance.configuration_values[AMOUNT]
            if not isinstance(amount, int):
                return Either.error(f"Invalid type for {AMOUNT!r}: expected int, got {type(amount).__name__}")
            action = a.map(create_task_instance("fiab_plugin_test.runtime.transform_increment", static_input_kw={"amount": amount}))
        elif factory_id == "product_join":
            a = lookup[instance.input_ids["a"]]
            b = lookup[instance.input_ids["b"]]
            action = a.join(b, dim="inputs").reduce(create_task_instance("fiab_plugin_test.runtime.product_join"))
        elif factory_id == "sink_file":
            data = lookup[instance.input_ids["data"]]
            fname = instance.configuration_values[FNAME]
            if not isinstance(fname, str):
                return Either.error(f"Invalid type for {FNAME!r}: expected str, got {type(fname).__name__}")
            with NodeMetadataContext(builder=_SINK_BUILDER_METADATA):
                action = data.map(create_task_instance("fiab_plugin_test.runtime.sink_file", static_input_kw={"fname": fname}))
        elif factory_id == "sink_filetree":
            data = lookup[instance.input_ids["data"]]
            path_root = instance.configuration_values[PATH_ROOT]
            depth = instance.configuration_values[DEPTH]
            if not isinstance(path_root, str):
                return Either.error(f"Invalid type for {PATH_ROOT!r}: expected str, got {type(path_root).__name__}")
            if not isinstance(depth, int):
                return Either.error(f"Invalid type for {DEPTH!r}: expected int, got {type(depth).__name__}")
            if depth < 0:
                return Either.error(f"Invalid value for {DEPTH!r}: expected non-negative, got {depth}")
            action = data.map(
                create_task_instance("fiab_plugin_test.runtime.sink_filetree", static_input_kw={"path_root": path_root, "depth": depth})
            )
        elif factory_id == "sink_image":
            data = lookup[instance.input_ids["data"]]
            images = instance.configuration_values[IMAGES]
            if not isinstance(images, int):
                return Either.error(f"Invalid type for {IMAGES!r}: expected int, got {type(images).__name__}")
            if images < 1:
                return Either.error(f"Invalid value for {IMAGES!r}: expected at least 1, got {images}")
            action = data.transform(_sink_image_task, [(idx,) for idx in range(images)], dim="idx")
        else:
            raise TypeError(factory_id)
        return Either.ok(action)


plugin = lambda: Plugin(catalogue=catalogue(), validator=validator, expander=expander, compiler=compiler)


def _make_source_text_block(text: str) -> BlueprintTemplateBlock:
    return BlueprintTemplateBlock(
        factory_id=BlockFactoryId("source_text"),
        instance=BlockInstance(
            configuration_values={TEXT: text} if text else {},
            input_ids={},
        ),
    )


_BLOCK_FIXED = BlockInstanceId("text_fixed")
_BLOCK_GLYPHS = BlockInstanceId("text_glyphs")
_BLOCK_EXAMPLE = BlockInstanceId("text_example")

_testBasic = BlueprintTemplate(
    display_name="testBasic",
    display_description="A minimal test template demonstrating fixed values, glyph substitution, and example values.",
    tags=["testTag", "second"],
    blocks={
        # Fixed: configuration value is a literal string -- no glyphs, no example override needed.
        _BLOCK_FIXED: _make_source_text_block("fixed text"),
        # Glyphs: value references two glyphs; greeting is pinned in local_glyphs,
        # name is provided only as an example the user should override.
        _BLOCK_GLYPHS: _make_source_text_block("${greeting} ${name}"),
        # Example only: no value in configuration_values; example_values shows
        # what a user might start with.
        _BLOCK_EXAMPLE: _make_source_text_block(""),
    },
    local_glyphs={"greeting": "hello"},
    example_values={
        _BLOCK_EXAMPLE: {
            TEXT: BlueprintTemplateExampleInput(
                example_value="text from example values",
                display_name="Message",
                display_description="The text that the source block will output.",
            )
        }
    },
    example_glyphs={
        "name": BlueprintTemplateExampleInput(
            example_value="world",
            display_name="Name",
            display_description="The name to greet.",
        )
    },
)

_BLOCK_EXCL = BlockInstanceId("text_excl")

_testExclusion = BlueprintTemplate(
    display_name="testExclusion",
    display_description="A minimal template used to verify admin exclusion via the settings route.",
    blocks={
        _BLOCK_EXCL: _make_source_text_block("exclusion test"),
    },
)

_BLOCK_REMAP = BlockInstanceId("text_remap")

_testRemapping = BlueprintTemplate(
    display_name="testRemapping",
    display_description="A minimal template used to verify glyph-name remapping at install time.",
    blocks={
        _BLOCK_REMAP: _make_source_text_block("${pluginGlyphOld}"),
    },
    local_glyphs={"localOld": "${pluginGlyphOld}"},
)

_BLOCK_FAIL_VAL = BlockInstanceId("fail_val_block")

_testFailValidation = BlueprintTemplate(
    display_name="testFailValidation",
    display_description="A template that references a non-existent factory and always fails validation.",
    blocks={
        _BLOCK_FAIL_VAL: BlueprintTemplateBlock(
            factory_id=BlockFactoryId("nonexistent_factory"),
            instance=BlockInstance(configuration_values={}, input_ids={}),
        ),
    },
)

plugin = lambda: Plugin(
    catalogue=catalogue(),
    validator=validator,
    expander=expander,
    compiler=compiler,
    blueprint_templates=(_testBasic, _testExclusion, _testRemapping, _testFailValidation),
)
