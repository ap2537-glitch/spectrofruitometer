# ---------------------------------
# Import libraries and modules from other scripts 
# ---------------------------------
from nicegui import ui, run
import re
from services import (
    read_instrument,
    save_experiment,
    save_sample_measurements,
    get_absorbance,
    get_experiments,
    get_samples_for_experiment,
    get_absorbance_records,
    CHANNEL_MAP,
)
from tortoise import Tortoise 
import pandas as pd 
from datetime import datetime

# ---------------------------------
#  Helper function for ordering channels when plotting in "Results"
# ---------------------------------

# Plot channels with wavelengths in order, keeping CH_VIS_1 last
PLOT_CHANNEL_ORDER = [k for k in CHANNEL_MAP.keys() if k != "CH_VIS_1"] + ["CH_VIS_1"]

# Map instrument channel labels to numeric wavelengths for plotting on a continuous axis
VIS_PLACEHOLDER_WL = 750.0  # place unlabelled VIS channel near NIR

def _channel_wavelength(label: str, fallback_idx: int) -> float:
    if label == "CH_VIS_1":
        return VIS_PLACEHOLDER_WL
    # Use the last numeric token in the label (e.g., 405 from "CH_PURPLE_F1_405NM")
    matches = re.findall(r'-?\d+(?:\.\d+)?', label)
    if matches:
        try:
            return float(matches[-1])
        except Exception:
            pass
    return float(fallback_idx)

CHANNEL_WAVELENGTHS = {ch: _channel_wavelength(ch, idx + 1) for idx, ch in enumerate(PLOT_CHANNEL_ORDER)}

# ---------------------------------
#  Main UI creation function
# ---------------------------------

def create_ui(app):
    def add_home_button():
        """Persistent footer Home button spanning the bottom of the viewport."""
        ui.button(
            'Home',
            icon='home',
            on_click=lambda: ui.navigate.to('/'),
        ).classes('w-full').props('color=primary').style(
            'position: fixed; bottom: 0; left: 0; width: 100%; z-index: 1000;'
        )

    def add_header():
        """Top header displayed on every page."""
        # 12 discrete rainbow segments across the header
        rainbow = [
             "#c355ff", "#b180ff", "#9999ff", "#80a6ff","#80d4ff",
             "#80ffe6", "#80ff80", "#d9ff80","#ffe680", 
            "#ffb266", "#ffa680",   "#ff9999",
        ]
        seg = 100 / len(rainbow)
        stops = []
        for i, color in enumerate(rainbow):
            start = i * seg
            end = (i + 1) * seg
            stops.append(f"{color} {start:.6f}%")
            stops.append(f"{color} {end:.6f}%")
        gradient = "linear-gradient(to right, " + ", ".join(stops) + ")"

        with ui.header(elevated=True).classes('items-center justify-center').style(f"background: {gradient};"):
            ui.label('JuiceLab').classes('text-h5 font-bold text-black')

    state = {
        'experiment_name': '',
        'operator_name': '',
        'dark_done': False,
        'blank_done': False,
        'experiment_completed': False,  
        'sample_measured': False,       
        'experiment_id': None,
        'dark_df': None,
        'blank_df': None,
    }

# ---------------------------------
#  Define home page
# ---------------------------------

### Home Page
    @ui.page('/')
    def home_page():
        ui.page_title('Home')
        add_header()
        with ui.row().classes('w-full no-wrap'):
            with ui.column().classes('col-3 offset-3'):
                with ui.card().classes('w-full'):
                    ui.label("Measurement App").classes('text-h5 text-center')
                    ui.separator()
                    ui.button("New experiment", icon='add', on_click= lambda: ui.navigate.to('/measure')).classes('w-full')
            with ui.column().classes('col-3'):
                with ui.card().classes('w-full'):
                    ui.label("View results").classes('text-h5 text-center')
                    ui.separator()
                    ui.button("View results", icon='table_chart', on_click= lambda: ui.navigate.to('/results')).classes('w-full')
        add_home_button()

# ---------------------------------
#  Define measurement page and sub-cards
# ---------------------------------
# Note that the ui.cards function has been used to create sub-cards within the measurement page
# which simplifies progression through the measurements steps.
    
### Measurement page (and sub-cards)  
    @ui.page('/measure')
    def measurement_page():
        ui.page_title('Measure')
        add_header()

        #  Experiment card: set the experiment name and operator name
        with ui.card().classes('w-full max-w-xl mx-auto mt-8') as experiment_card:
            ui.label('Experiment details').classes('text-h5 mb-4')

            exp_name_input = ui.input('Experiment name').classes('w-full')
            op_name_input = ui.input('Operator name').classes('w-full mt-2')

            with ui.row().classes('justify-end mt-4'):
                def go_to_dark():
                    exp_name_validation = exp_name_input.value.strip()
                    op_name_input_validation = op_name_input.value.strip()
                    if not exp_name_validation or not op_name_input_validation:
                        ui.notify('Please enter experiment and operator names', type='negative')
                        return
                    state['experiment_name'] = exp_name_validation
                    state['operator_name'] = op_name_input_validation
                    state['dark_done'] = False
                    state['blank_done'] = False
                    state['experiment_id'] = None
                    state['dark_df'] = None
                    state['blank_df'] = None

                    experiment_card.visible = False
                    dark_card.visible = True

                ui.button(icon='arrow_forward', on_click=go_to_dark).props(
                    'round flat color=primary'
                )

        #  Dark card: used for taking spectral reading without LED on
        with ui.card().classes('w-full max-w-xl mx-auto mt-8') as dark_card:
            dark_card.visible = False

            ui.label('Dark measurement').classes('text-h5 mb-4')
            ui.label('Close cuvette chamber before measuring.').classes('text-body2 mb-2')
            
            async def dark_measure():
                dark_button.disable()
                ui.notify('Measurement in progress...', type='notification')
                df = await run.io_bound(read_instrument, "DARK")
                state['dark_df'] = df
                state['dark_done'] = True
                ui.notify('Measurement complete', type='positive')
                dark_card.visible = False
                blank_card.visible = True

            dark_button = ui.button('Measure', icon='analytics', on_click=dark_measure).props(
                'flat color=primary'
            ).classes(
                'justify-end w-full')

        #  Blank card: used for taking spectral reading with blank solution
        with ui.card().classes('w-full max-w-xl mx-auto mt-8') as blank_card:
            blank_card.visible = False

            ui.label('Blank measurement').classes('text-h5 mb-4')
            ui.label('Add cuvette containing blank solution').classes('text-body2 mb-2')
            input_blank_name = ui.input('Blank name').classes('w-full mb-2')
            
            async def blank_measure():
                blank_validation = input_blank_name.value.strip()
                if not blank_validation:
                    ui.notify('Please enter a blank name', type='negative')
                    return
                if state['dark_df'] is None:
                    ui.notify('Please complete dark measurement first', type='negative')
                    return
                measure_button.disable()
                ui.notify('Measurement in progress...', type='notification')
                try:
                    df = await run.io_bound(read_instrument)
                    state['blank_df'] = df
                    state['blank_done'] = True
                    experiment_id = await run.io_bound(
                        save_experiment,
                        state['experiment_name'],
                        state['operator_name'],
                        blank_validation,
                        state['dark_df'],
                        df,
                    )
                    state['experiment_id'] = experiment_id
                except Exception as exc:
                    ui.notify(f'Failed to save experiment: {exc}', type='negative')
                    measure_button.enable()
                    return
                ui.notify('Measurement complete', type='positive')
                blank_card.visible = False
                sample_card.visible = True
                
            measure_button = ui.button("Measure:", icon='analytics', on_click=blank_measure).props(
                'flat color=primary'
                ).classes(
                'justify-end w-full')
            



        #  Single Sample card: used for taking spectral reading of a sample
        with ui.row().classes('w-full justify-center items-stretch gap-4'):
            with ui.card().classes('w-full max-w-sm mx-auto mt-8') as sample_card:
                sample_card.visible = False
                

                # Re-usable sample form
                ui.label('Sample measurement').classes('text-h5 mb-2 w-full')
                ui.label("Notes:").classes('text-body2 mb-2 w-full')
                with ui.list().props('dense separator'):
                    ui.item("1. Place cuvette containing sample into chamber and close lid").classes('text-body2')
                    ui.item("2. If creating a standard curve ensure samples are named as follows: [sample_name]_[concentration]").classes('text-body2')
                    ui.item("3. Press 'Measure' to take measurement").classes('text-body2')
                    ui.item("4. Press 'Clear' to reset sample name and take another measurement").classes('text-body2')
                sample_name_input = ui.input('Sample name').classes('w-full mb-2')

                spinner = ui.spinner('dots', size='lg', color='primary').classes('w-full mb-2')
                spinner.visible = False
                sample_button = None  # will assign after defining handler

                async def on_sample_button_click():
                    # Ensure sample name entered
                    sample_validation = sample_name_input.value.strip()
                    if not sample_validation:
                        ui.notify('Please enter a sample name', type='negative')
                        return
                    if not state.get('experiment_id'):
                        ui.notify('Please complete dark and blank measurements first', type='negative')
                        return
                    spinner.visible = True
                    sample_button.disable()
                    ui.notify('Measurement in progress...', type='notification')

                    try:
                        df = await run.io_bound(read_instrument)
                        await run.io_bound(
                            save_sample_measurements,
                            state['experiment_id'],
                            sample_validation,
                            df,
                        )
                    except Exception as exc:
                        ui.notify(f'Failed to save measurement: {exc}', type='negative')
                        spinner.visible = False
                        sample_button.enable()
                        return

                    ui.notify('Measurement complete', type='positive')
                    spinner.visible = False
                    
                    complete_expt_button.enable()
                    clear_button.visible = True
                    sample_button.visible = False
                
                    graphic_card.visible = True

                    # Reorder for plotting so wavelengths run 405–855 with CH_VIS_1 last
                    first_row = df.iloc[0]
                    categories = PLOT_CHANNEL_ORDER
                    values = [float(first_row.get(ch, 0)) for ch in categories]

 
                    echart.options['xAxis']['data'] = categories
                    echart.options['series'][0]['data'] = values       
                    return
                
                def clear_sample_fields():
                    clear_button.visible = False
                    sample_name_input.value = ''
                    sample_button.enable()
                    sample_button.visible = True


                sample_button = ui.button(
                    'Measure',
                    icon='science',
                    on_click=on_sample_button_click,
                ).classes('w-full')
                
                clear_button = ui.button(
                    'Clear',
                    icon='clear',
                    on_click = clear_sample_fields
                ).classes('w-full mt-2')
                clear_button.visible = False

                ui.separator().classes('my-2')

                with ui.row().classes('w-full'):
                    def complete_experiment():
                        ui.navigate.to('/results')
                    complete_expt_button = ui.button(
                        'Complete experiment',
                        icon='check',
                        on_click=complete_experiment,
                    ).classes('w-full').props('color=primary')
                    complete_expt_button.disable()
            with ui.card().classes('w-full max-w-sm mx-auto mt-8') as graphic_card:
                graphic_card.visible = False
                echart = ui.echart({
                    'tooltip': {
                        'trigger': 'axis',
                        'axisPointer': {'type': 'shadow'},  
                    },
                    'xAxis': {
                        'type': 'category',
                        'data': [],               
                        'axisLabel': {'rotate': 45},  
                    },
                    'yAxis': {
                        'type': 'value',
                        'name': 'Counts',
                    },
                    'series': [{
                        'type': 'bar',
                        'name': 'Spectrum',
                        'data': [],               
                    }],
                }).classes('w-full').style('height: 70vh')
        add_home_button()
        
# ---------------------------------
#  Define results page
# ---------------------------------
    @ui.page('/results')
    def results_page() -> None:
        add_header()
        # Use instrument labels with wavelengths in order and CH_VIS_1 last
        channels = PLOT_CHANNEL_ORDER

        def sample_sort_key(name: str):
            """Sort samples by full numeric value (e.g. 1.5, 2, 2.5, 10, 20)."""
            text = str(name)
            # Prefer the final underscore-separated token
            last_token = text.rsplit('_', 1)[-1]
            try:
                return (0, float(last_token))
            except Exception:
                pass

            # Fallback: any numeric substring
            match = re.search(r'(-?\\d+(?:\\.\\d+)?)', text)
            if match:
                try:
                    return (0, float(match.group(1)))
                except Exception:
                    pass

            # Last resort: lexical
            return (1, text.lower())

        # Newest experiments first; within each experiment, samples ordered oldest-first
        experiments = sorted(get_experiments(), key=lambda e: e.date, reverse=True)

        # Build tree structure: experiments as parents, samples as children
        tree_nodes = []
        sample_lookup = {}
        experiment_lookup = {}
        experiment_name_lookup = {}
        experiment_sample_order = {}
        for exp in experiments:
            absorb_rows = get_absorbance_records(exp.id)
            # Unique sample names, sorted numerically ascending when possible
            sample_names = sorted(
                {r.get('sample_name', 'sample') for r in absorb_rows},
                key=sample_sort_key,
            )
            experiment_sample_order[exp.id] = sample_names
            exp_node_id = f'exp-{exp.id}'
            experiment_lookup[exp_node_id] = exp.id
            experiment_name_lookup[exp_node_id] = exp.experiment_name
            children = []
            for s in sample_names:
                # compose a stable node id so we can resolve back to experiment/sample
                node_id = f"exp-{exp.id}-sample-{s}"
                children.append({'id': node_id, 'label': s or 'sample'})
                sample_lookup[node_id] = {'experiment_id': exp.id, 'sample_name': s}
            tree_nodes.append({
                'id': f'exp-{exp.id}',
                'label': f"{exp.experiment_name} ({exp.date.strftime('%Y-%m-%d')})",
                'children': children,
            })

        ui.label('Results').classes('text-h5 mb-2')

        with ui.row().classes('w-full no-wrap items-stretch'):   # no-wrap = keep them on one line
            # LEFT: 4/12 = 1/3 of the row
            with ui.column().classes('col-4'):
                with ui.card().classes('w-full').style('height: 80vh; display: flex; flex-direction: column;'):
                    ui.label('Experiments / Samples').classes('text-h6 mb-2')
                    results_tree = ui.tree(
                        tree_nodes,
                        label_key='label',
                        on_select=lambda e: on_tree_select(e),
                    ).classes('w-full').style('flex: 1 1 auto; overflow-y: auto;')

            # RIGHT: 8/12 = 2/3 of the row
            with ui.column().classes('col-8') as detail_column:
                with ui.card().classes('w-full').style('height: 80vh; display: flex; flex-direction: column;'):
                    detail_title = ui.label(
                        'Select a sample to view absorbance'
                    ).classes('text-h6')
                    charts_area = ui.column().classes('gap-3 w-full').style('flex: 1 1 auto;')


        def on_tree_select(event):
            """Handle selection from the NiceGUI tree; event.value is the selected node identifier."""
            node_id = None
            if hasattr(event, 'value'):
                node_id = event.value
            elif isinstance(event, dict):
                node_id = event.get('value')

            if node_id is None:
                return
            if isinstance(node_id, (list, tuple)) and node_id:
                node_id = node_id[0]

            mode = None
            sample_name = None
            experiment_id = None

            if node_id in sample_lookup:
                node_info = sample_lookup[node_id]
                experiment_id = node_info['experiment_id']
                sample_name = node_info['sample_name']
                mode = 'sample'
            elif node_id in experiment_lookup:
                experiment_id = experiment_lookup[node_id]
                mode = 'experiment'
            else:
                return

            if mode == 'sample':
                detail_title.text = f"Sample: {sample_name} (Experiment {experiment_id})"
            else:
                exp_title = experiment_name_lookup.get(node_id, f"Experiment {experiment_id}")
                detail_title.text = f"Experiment {experiment_id}: {exp_title}"

            charts_area.clear()

            try:
                absorb_rows = get_absorbance_records(experiment_id)
            except Exception as exc:
                ui.notify(f'Failed to load absorbance: {exc}', type='negative')
                return

            if not absorb_rows:
                ui.notify('No absorbance data for this experiment', type='warning')
                return

            # Build data per sample for this experiment
            sample_data = {}
            for row in absorb_rows:
                s_name = str(row.get('sample_name') or 'sample')
                points = []
                for ch in channels:
                    wl = CHANNEL_WAVELENGTHS.get(ch)
                    if wl is None:
                        continue
                    points.append([wl, float(row.get(ch, 0) or 0)])
                sample_data[s_name] = sorted(points, key=lambda p: p[0])

            series = []
            if mode == 'sample':
                if sample_name not in sample_data:
                    ui.notify('No absorbance data for this sample', type='warning')
                    return
                series.append({
                    'name': sample_name,
                    'type': 'line',
                    'data': sample_data[sample_name],
                    'showSymbol': True,
                    'symbol': 'circle',
                    'symbolSize': 7,
                    'lineStyle': {'width': 3},
                })
            else:
                # Maintain the same ordering used in the tree for consistent legend ordering
                ordered_names = experiment_sample_order.get(experiment_id, [])
                used = set()
                for name in ordered_names:
                    if name not in sample_data:
                        continue
                    series.append({
                        'name': name,
                        'type': 'line',
                        'data': sample_data[name],
                        'showSymbol': True,
                        'symbol': 'circle',
                        'symbolSize': 5,
                        'lineStyle': {'width': 1.5},
                    })
                    used.add(name)
                # Add any additional samples not present when the tree was built
                for name, values in sample_data.items():
                    if name in used:
                        continue
                    series.append({
                        'name': name,
                        'type': 'line',
                        'data': values,
                        'showSymbol': True,
                        'symbol': 'circle',
                        'symbolSize': 5,
                        'lineStyle': {'width': 1.5},
                    })

            with charts_area:
                with ui.card().classes('w-full').style('flex: 1 1 auto; display: flex; flex-direction: column;'):
                    ui.echart({
                        'tooltip': {'trigger': 'axis'},
                        'legend': {
                            'type': 'plain',  # single view; wrap instead of paginate
                            'orient': 'horizontal',
                            'bottom': 26,
                            'left': 'center',
                            'itemWidth': 18,
                            'itemHeight': 10,
                            'padding': [6, 12, 6, 12],
                        },
                        # Contain labels so axis titles stay centred on narrower windows
                        'grid': {'left': '8%', 'right': '5%', 'top': '6%', 'bottom': 120, 'containLabel': True},
                        'xAxis': {
                            'type': 'value',
                            'name': 'Wavelength (nm)',
                            'boundaryGap': False,
                            'min': 'dataMin',  # avoid showing 0 when wavelengths start above 0
                            'max': 'dataMax',
                            'nameLocation': 'middle',
                            'nameGap': 32,
                            'nameTextStyle': {'align': 'center'},
                        },
                        'yAxis': {
                            'type': 'value',
                            'name': 'Absorbance',
                            'nameLocation': 'middle',
                            'nameGap': 45,
                            'nameTextStyle': {'align': 'center'},
                        },
                        'series': series,
                    }).classes('w-full').style('flex: 1 1 auto; min-height: 0; width: 100%;')

        results_tree.on('select', on_tree_select)
        add_home_button()
